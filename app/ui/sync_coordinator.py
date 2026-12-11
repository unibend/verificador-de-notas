"""Single shared SyncCoordinator bridging pure-Python SyncService, updates, and PySide6 views."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from PySide6.QtCore import QObject, QThread, QTimer, Signal

from .. import __version__
from ..core.auth import AuthManager
from ..core.desktop_integration import get_install_status
from ..core.leader import LeaderCoordinator
from ..core.logger import get_logger, setup_logging
from ..core.models import AppPreferences, SyncResult
from ..core.moodle_client import LiveMoodleClient, MockMoodleClient, MoodleError
from ..core.paths import get_db_path, get_mock_db_path
from ..core.storage import StorageRepository
from ..core.sync_service import SyncService
from ..core.updater import (
    UpdateCheckResult,
    check_latest_release,
    download_and_verify_update,
)
from .layout_state import UiLayoutManager
from .notifications import NotificationManager

logger = get_logger("sync_coordinator")


class _SyncWorker(QThread):
    progress_changed = Signal(str)
    completed = Signal(object)  # SyncResult

    def __init__(
        self,
        sync_service: SyncService,
        token: str,
        leader_check: Optional[Callable[[], bool]] = None,
        cancel_event: Optional[threading.Event] = None,
    ):
        super().__init__()
        self.sync_service = sync_service
        self.token = token
        self.leader_check = leader_check
        self.cancel_event = cancel_event

    def run(self) -> None:
        result = self.sync_service.run_sync(
            token=self.token,
            progress_cb=self.progress_changed.emit,
            leader_check=self.leader_check,
            cancel_event=self.cancel_event,
        )
        self.completed.emit(result)


class _UpdateCheckWorker(QThread):
    completed = Signal(object, bool)  # UpdateCheckResult, manual

    def __init__(self, current_version: str, manual: bool):
        super().__init__()
        self.current_version = current_version
        self.manual = manual

    def run(self) -> None:
        res = check_latest_release(current_version=self.current_version)
        self.completed.emit(res, self.manual)


class _OtaDownloadWorker(QThread):
    progress = Signal(int, int)
    completed = Signal(bool, object, str)  # success, staged_path_or_none, error_msg

    def __init__(self, check_result: UpdateCheckResult, cancel_event: Optional[threading.Event] = None):
        super().__init__()
        self.check_result = check_result
        self.cancel_event = cancel_event

    def run(self) -> None:
        try:
            staged = download_and_verify_update(
                self.check_result,
                progress_cb=lambda done, total: self.progress.emit(done, total),
                cancel_event=self.cancel_event,
            )
            self.completed.emit(True, staged, "")
        except Exception as exc:
            self.completed.emit(False, None, str(exc))


class SyncCoordinator(QObject):
    """Single source of truth for sync, auth, preferences, background timers, and updates."""

    sync_started = Signal()
    sync_cancelling = Signal()
    sync_progress = Signal(str)
    sync_finished = Signal(object)  # SyncResult
    auth_changed = Signal(bool, str)  # is_authenticated, username
    preferences_changed = Signal(object)  # AppPreferences
    toast_requested = Signal(str, str)  # level, message
    toast_action_requested = Signal(str, str, str, object)  # level, message, action_label, callback
    open_url_requested = Signal(str)
    update_check_started = Signal(bool)  # manual
    update_check_finished = Signal(object, bool)  # UpdateCheckResult, manual
    ota_download_progress = Signal(int, int)
    ota_finished = Signal(bool, str)
    ota_restart_requested = Signal(object, object)  # Path(staged), Path(target)

    def __init__(
        self,
        force_mock: bool = False,
        force_dev: bool = False,
        launched_minimized: bool = False,
        boot_delay_ms: int = 60_000,
        startup_update_delay_ms: Optional[int] = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.live_repository = StorageRepository(db_path=get_db_path())
        self.mock_repository = StorageRepository(db_path=get_mock_db_path())
        setup_logging(repository=self.live_repository)

        self.leader = LeaderCoordinator(self.live_repository)
        self.leader.claim_leadership()
        self.layout_manager = UiLayoutManager(self.load_ui_layout, self.save_ui_layout, self)

        self.preferences = self.live_repository.load_preferences()
        if force_mock:
            self.preferences.use_mock_transport = True
        if force_dev:
            self.preferences.developer_mode = True
        self.live_repository.save_preferences(self.preferences)

        self.auth = AuthManager(use_keyring=True)
        self.live_client = LiveMoodleClient()
        self.mock_client = MockMoodleClient()
        self.sync_service = SyncService(
            repository=self.active_repository,
            transport=self.active_transport,
        )
        self.notifications = NotificationManager(self)

        self._worker: Optional[_SyncWorker] = None
        self._cancel_event: Optional[threading.Event] = None
        self._background_run = False

        self._update_worker: Optional[_UpdateCheckWorker] = None
        self._ota_worker: Optional[_OtaDownloadWorker] = None
        self._ota_target_path: Optional[Path] = None
        self.latest_update_result: Optional[UpdateCheckResult] = None
        self.launched_minimized = launched_minimized

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_timer_tick)
        self.apply_timer_settings()

        self._boot_sync_pending = False
        self._boot_sync_timer = QTimer(self)
        self._boot_sync_timer.setSingleShot(True)
        self._boot_sync_timer.timeout.connect(self._on_boot_sync_timeout)

        if launched_minimized and self.is_authenticated() and boot_delay_ms >= 0:
            self._boot_sync_pending = True
            self._boot_sync_timer.start(boot_delay_ms)
            logger.info(
                f"Inicio minimizado en bandeja: primera verificación programada en {max(1, boot_delay_ms // 1000)}s."
            )

        self._startup_update_timer = QTimer(self)
        self._startup_update_timer.setSingleShot(True)
        self._startup_update_timer.timeout.connect(self._on_startup_update_timeout)
        upd_delay = (
            startup_update_delay_ms
            if startup_update_delay_ms is not None
            else (65_000 if launched_minimized else 5_000)
        )
        if upd_delay > 0 and self.preferences.auto_check_updates:
            self._startup_update_timer.start(upd_delay)

        self._heartbeat_timer = QTimer(self)
        self._heartbeat_timer.setInterval(10_000)
        self._heartbeat_timer.timeout.connect(self._on_heartbeat_tick)
        self._heartbeat_timer.start()

    @property
    def active_transport(self):
        return self.mock_client if self.preferences.use_mock_transport else self.live_client

    @property
    def active_repository(self) -> StorageRepository:
        return self.mock_repository if self.preferences.use_mock_transport else self.live_repository

    @property
    def repository(self) -> StorageRepository:
        """Return the active mode's isolated academic/dump repository."""
        return self.active_repository

    def claim_leadership(self) -> None:
        """Promote this instance to active leader (last-used wins)."""
        self.leader.claim_leadership()

    def is_leader(self, auto_claim_if_stale: bool = True) -> bool:
        return self.leader.is_leader(auto_claim_if_stale=auto_claim_if_stale)

    def _on_heartbeat_tick(self) -> None:
        self.leader.touch_heartbeat()

    def load_ui_layout(self) -> Dict[str, Any]:
        return self.live_repository.load_ui_layout()

    def save_ui_layout(self, layout: Dict[str, Any]) -> None:
        self.live_repository.save_ui_layout(layout)

    def is_syncing(self) -> bool:
        return self._worker is not None and self._worker.isRunning()

    def is_checking_updates(self) -> bool:
        return self._update_worker is not None and self._update_worker.isRunning()

    def is_downloading_update(self) -> bool:
        return self._ota_worker is not None and self._ota_worker.isRunning()

    def is_authenticated(self) -> bool:
        if self.preferences.use_mock_transport:
            return True
        return bool(self.get_active_token())

    def get_active_token(self) -> Optional[str]:
        # Always isolate Mock mode from real keyring credentials
        if self.preferences.use_mock_transport:
            return self.mock_client.valid_token
        return self.auth.get_token(self.preferences.active_username)

    def notify_window_opened_manually(self) -> None:
        """Cancel the 60s auto-start grace timer and verify right away when the user opens the app."""
        if self._boot_sync_pending or self._boot_sync_timer.isActive():
            self._boot_sync_timer.stop()
            self._boot_sync_pending = False
            logger.info("Ventana abierta manualmente durante espera inicial: omitiendo espera de 60s e iniciando verificación.")
            self.trigger_sync(is_background=False)

    def _on_boot_sync_timeout(self) -> None:
        self._boot_sync_pending = False
        self.trigger_sync(is_background=True)

    def _on_startup_update_timeout(self) -> None:
        if not self.preferences.auto_check_updates:
            return
        if time.time() - self.preferences.last_update_check_ts < 12 * 3600:
            return
        self.check_for_updates(manual=False)

    def login(self, username: str, password: str) -> tuple[bool, str]:
        self.claim_leadership()
        try:
            clean_user, clean_pass = self.auth.validate_login_inputs(username, password)
            token = self.active_transport.login(clean_user, clean_pass)
            self.sync_service._flush_dumps()
            if not self.preferences.use_mock_transport:
                self.auth.store_token(clean_user, token)
                self.preferences.active_username = clean_user
                self.live_repository.save_preferences(self.preferences)
            self.auth_changed.emit(True, clean_user)
            self.toast_requested.emit("success", f"Sesión iniciada como {clean_user}.")
            return True, "Sesión iniciada correctamente."
        except (ValueError, MoodleError) as exc:
            self.sync_service._flush_dumps()
            return False, str(exc)

    def login_mock_demo(self) -> None:
        self.claim_leadership()
        self.preferences.use_mock_transport = True
        self.live_repository.save_preferences(self.preferences)
        self.sync_service.set_transport(self.mock_client)
        self.sync_service.repository = self.mock_repository
        self.mock_client.login("estudiante.uneti", "MockPassword123")
        self.preferences_changed.emit(self.preferences)
        self.auth_changed.emit(True, "estudiante.uneti (Mock)")
        self.toast_requested.emit("info", "Modo Mock activado con base de datos aislada.")
        self.trigger_sync(is_background=False)

    def logout(self) -> None:
        self.claim_leadership()
        self._timer.stop()
        self._boot_sync_timer.stop()
        self._boot_sync_pending = False
        if self.preferences.active_username:
            self.auth.clear_token(self.preferences.active_username)
        self.preferences.active_username = ""
        self.preferences.auto_sync_enabled = False
        self.preferences.use_mock_transport = False
        self.live_repository.save_preferences(self.preferences)
        self.live_repository.clear_academic_data()
        self.sync_service.set_transport(self.live_client)
        self.sync_service.repository = self.live_repository
        self.auth_changed.emit(False, "")
        self.preferences_changed.emit(self.preferences)
        self.toast_requested.emit("info", "Sesión cerrada y datos locales limpiados.")

    def update_preferences(self, updated: AppPreferences) -> None:
        self.claim_leadership()
        transport_changed = updated.use_mock_transport != self.preferences.use_mock_transport
        self.preferences = updated
        self.live_repository.save_preferences(updated)
        if transport_changed:
            self.sync_service.set_transport(self.active_transport)
            self.sync_service.repository = self.active_repository
        self.apply_timer_settings()
        self.preferences_changed.emit(self.preferences)

    def toggle_theme(self) -> str:
        self.claim_leadership()
        next_theme = "light" if self.preferences.theme == "dark" else "dark"
        self.preferences.theme = next_theme
        self.live_repository.save_preferences(self.preferences)
        self.preferences_changed.emit(self.preferences)
        return next_theme

    def apply_timer_settings(self) -> None:
        self._timer.stop()
        if self.preferences.auto_sync_enabled and self.is_authenticated():
            interval_ms = max(1, self.preferences.sync_interval_minutes) * 60 * 1000
            self._timer.start(interval_ms)

    def _on_timer_tick(self) -> None:
        if not self.leader.is_leader(auto_claim_if_stale=True):
            logger.debug("Background timer skipped: another instance is currently the active leader.")
            return
        self.trigger_sync(is_background=True)

    def trigger_sync(self, is_background: bool = False) -> None:
        if self._boot_sync_pending or self._boot_sync_timer.isActive():
            self._boot_sync_timer.stop()
            self._boot_sync_pending = False

        if is_background:
            if not self.leader.is_leader(auto_claim_if_stale=True):
                return
        else:
            self.claim_leadership()

        if self.is_syncing():
            if not is_background:
                self.toast_requested.emit("info", "Ya hay una sincronización en curso.")
            return

        token = self.get_active_token()
        if not token:
            if not is_background:
                self.toast_requested.emit("warning", "Inicie sesión en Configuración o active Modo Mock.")
            return

        self._background_run = is_background
        self._cancel_event = threading.Event()
        self.sync_started.emit()
        self._worker = _SyncWorker(
            self.sync_service,
            token,
            leader_check=lambda: self.leader.is_leader(auto_claim_if_stale=False),
            cancel_event=self._cancel_event,
        )
        self._worker.progress_changed.connect(self.sync_progress.emit)
        self._worker.completed.connect(self._on_sync_completed)
        self._worker.start()

    def cancel_sync(self) -> bool:
        """Request cooperative cancellation of the currently running verification."""
        if not self.is_syncing() or self._cancel_event is None:
            return False
        if self._cancel_event.is_set():
            return False
        self._cancel_event.set()
        self.sync_cancelling.emit()
        logger.info("Usuario solicitó detener la verificación en curso.")
        return True

    def _on_sync_completed(self, result: SyncResult) -> None:
        if self._worker is not None:
            self._worker.deleteLater()
            self._worker = None
        self._cancel_event = None

        self.sync_finished.emit(result)

        if result.cancelled:
            self.toast_requested.emit("info", "Verificación detenida. No se guardaron cambios.")
            return

        if not result.success:
            if result.token_expired:
                self.toast_requested.emit("error", "Su sesión expiró. Vuelva a iniciar sesión en Configuración.")
            elif not getattr(self, "_background_run", False):
                self.toast_requested.emit("error", result.error_message)
            return

        if result.changes and not result.is_initial_sync:
            self.notifications.notify_changes(
                result.changes,
                notify_grades=self.preferences.notify_grades,
                notify_events=self.preferences.notify_events,
                prefs=self.preferences,
            )
            self.toast_requested.emit(
                "success",
                f"Sincronizado: {len(result.changes)} cambio(s) detectado(s).",
            )
        elif not getattr(self, "_background_run", False):
            if result.is_initial_sync:
                self.toast_requested.emit("success", "Sincronización inicial completada.")
            else:
                self.toast_requested.emit("success", "Sincronización completada sin cambios nuevos.")

    def check_for_updates(self, manual: bool = False) -> None:
        if self.is_checking_updates() or self.is_downloading_update():
            if manual:
                self.toast_requested.emit("info", "Ya hay una comprobación o descarga de actualización en curso.")
            return
        self.update_check_started.emit(manual)
        self._update_worker = _UpdateCheckWorker(__version__, manual)
        self._update_worker.completed.connect(self._on_update_check_completed)
        self._update_worker.start()

    def _on_update_check_completed(self, result: UpdateCheckResult, manual: bool) -> None:
        if self._update_worker is not None:
            self._update_worker.deleteLater()
            self._update_worker = None
        self.latest_update_result = result
        if result.success:
            self.preferences.last_update_check_ts = int(time.time())
            self.live_repository.save_preferences(self.preferences)

        self.update_check_finished.emit(result, manual)

        if not result.success:
            logger.debug(f"Update check failed: {result.error_message}")
            if manual:
                self.toast_requested.emit("error", result.error_message)
            return

        if result.update_available:
            if result.can_apply_ota:
                self.toast_action_requested.emit(
                    "info",
                    f"Nueva versión disponible: v{result.latest_version}",
                    "Actualizar ahora",
                    lambda r=result: self.start_ota_update(r),
                )
            else:
                self.toast_action_requested.emit(
                    "info",
                    f"Nueva versión v{result.latest_version} disponible en GitHub.",
                    "Ver descarga",
                    lambda url=result.release_url: self.open_url_requested.emit(url),
                )
        elif manual:
            self.toast_requested.emit("success", f"Ya tienes la versión más reciente (v{result.current_version}).")

    def start_ota_update(self, result: Optional[UpdateCheckResult] = None) -> None:
        target_res = result or self.latest_update_result
        if target_res is None or not target_res.update_available:
            self.toast_requested.emit("info", "No hay actualizaciones pendientes.")
            return
        if not target_res.can_apply_ota:
            self.open_url_requested.emit(target_res.release_url)
            return
        if self.is_downloading_update():
            return

        status = get_install_status()
        if status.running_from_installed:
            target_binary = status.paths.installed_binary
        elif status.is_installed and status.paths.installed_binary.exists():
            target_binary = status.paths.installed_binary
        elif status.package_info.source_path is not None:
            target_binary = status.package_info.source_path
        else:
            self.open_url_requested.emit(target_res.release_url)
            return

        self._ota_target_path = target_binary
        self._ota_worker = _OtaDownloadWorker(target_res)
        self._ota_worker.progress.connect(self.ota_download_progress.emit)
        self._ota_worker.completed.connect(self._on_ota_download_completed)
        self._ota_worker.start()

    def _on_ota_download_completed(self, success: bool, staged_path: object, error_msg: str) -> None:
        if self._ota_worker is not None:
            self._ota_worker.deleteLater()
            self._ota_worker = None
        if not success or staged_path is None or self._ota_target_path is None:
            msg = error_msg or "No se pudo descargar la actualización."
            logger.error(f"OTA download error: {msg}")
            self.ota_finished.emit(False, msg)
            self.toast_requested.emit("error", msg)
            return

        self.ota_finished.emit(True, "Actualización lista. Reiniciando aplicación...")
        self.ota_restart_requested.emit(staged_path, self._ota_target_path)

    def test_notification_and_sound(self) -> None:
        self.notifications.notify(
            "Prueba de Alerta UNETI",
            "Las notificaciones visuales y el timbre están funcionando correctamente.",
            prefs=self.preferences,
            play_sound=True,
        )
        self.toast_requested.emit("info", "Alerta y timbre de prueba ejecutados.")

    def simulate_mock_change(self) -> None:
        self.claim_leadership()
        if not self.preferences.use_mock_transport:
            self.preferences.use_mock_transport = True
            self.live_repository.save_preferences(self.preferences)
            self.sync_service.set_transport(self.mock_client)
            self.sync_service.repository = self.mock_repository
            self.preferences_changed.emit(self.preferences)
            self.auth_changed.emit(True, "estudiante.uneti (Mock)")

        # Ensure an initial mock baseline exists before injecting changes so deltas are always detected
        if not self.mock_repository.has_snapshot():
            self.sync_service.run_sync(self.mock_client.valid_token)

        summary = self.mock_client.inject_sample_changes()
        self.toast_requested.emit("info", summary)
        self.trigger_sync(is_background=False)

    def request_undo_toast(self, message: str, undo_callback: Callable[[], None]) -> None:
        self.toast_action_requested.emit("info", message, "Deshacer", undo_callback)

    def shutdown(self) -> None:
        self._timer.stop()
        self._boot_sync_timer.stop()
        self._boot_sync_pending = False
        self._startup_update_timer.stop()
        self._heartbeat_timer.stop()
        if self._cancel_event is not None:
            self._cancel_event.set()
        if self._worker is not None and self._worker.isRunning():
            self._worker.quit()
            self._worker.wait(2000)
        if self._update_worker is not None and self._update_worker.isRunning():
            self._update_worker.quit()
            self._update_worker.wait(1000)
        if self._ota_worker is not None and self._ota_worker.isRunning():
            self._ota_worker.quit()
            self._ota_worker.wait(1000)
        self.leader.release_leadership()
