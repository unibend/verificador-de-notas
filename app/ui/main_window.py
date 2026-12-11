"""Modern tabbed MainWindow for Verificador de Notas UNETI v4."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, Optional

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core.models import AppPreferences, SyncResult
from .sync_coordinator import SyncCoordinator
from .theme import build_stylesheet, get_palette
from .views.activity_view import ActivityView
from .views.dashboard_view import DashboardView
from .views.developer_view import DeveloperView
from .views.events_view import EventsView
from .views.grades_view import GradesView
from .views.settings_view import SettingsView
from .widgets import FlowLayout


class MainWindow(QMainWindow):
    """Primary desktop window with adaptive navigation bar and stacked views."""

    def __init__(self, coordinator: SyncCoordinator, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.coordinator = coordinator
        self.tray = None
        self._compact_topbar: Optional[bool] = None

        self.setWindowTitle(f"Verificador de Notas UNETI v{__version__}")
        self.setMinimumSize(720, 520)
        self.resize(1120, 720)

        icon_path = Path(__file__).resolve().parents[2] / "icon.png"
        if not icon_path.exists():
            icon_path = Path(__file__).resolve().parents[2] / "icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self._toast_action_cb: Optional[Callable[[], None]] = None
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)

        self._build_ui()
        self.coordinator.layout_manager.register_window(self)
        self._connect_signals()
        self._apply_theme(self.coordinator.preferences.theme)
        self._sync_dev_tab_visibility()
        self._relayout_topbar(force=True)

        # Route unauthenticated first-time users directly to Settings login form
        if not self.coordinator.is_authenticated():
            self._switch_tab("settings")
        else:
            self._switch_tab("dashboard")
            if (
                self.coordinator.preferences.use_mock_transport
                and not self.coordinator.repository.has_snapshot()
                and not self.coordinator.launched_minimized
            ):
                QTimer.singleShot(150, lambda: self.coordinator.trigger_sync(is_background=False))

    def _build_ui(self) -> None:
        root_widget = QWidget()
        root_widget.setObjectName("RootCanvas")
        self.setCentralWidget(root_widget)

        root_layout = QVBoxLayout(root_widget)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Adaptive TopBar (1 row on wide desktop, 2 clean rows on compact windows)
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_outer = QVBoxLayout(top_bar)
        top_outer.setContentsMargins(16, 8, 16, 6)
        top_outer.setSpacing(4)

        self._top_row1 = QHBoxLayout()
        self._top_row1.setSpacing(12)

        self._brand_lbl = QLabel("Verificador UNETI")
        self._brand_lbl.setObjectName("BrandTitle")
        self._brand_lbl.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._top_row1.addWidget(self._brand_lbl)

        self._nav_host = QWidget()
        nav_flow = FlowLayout(self._nav_host, margin=0, h_spacing=4, v_spacing=2)
        self._nav_buttons: Dict[str, QPushButton] = {}
        for key, label in (
            ("dashboard", "Inicio"),
            ("events", "Entregas y Eventos"),
            ("grades", "Calificaciones"),
            ("activity", "Actividad"),
            ("settings", "Configuración"),
            ("developer", "Desarrollador"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("NavTab")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _c=False, k=key: self._switch_tab(k))
            self._nav_buttons[key] = btn
            nav_flow.addWidget(btn)

        self._top_spacer = QWidget()
        self._top_spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        self.verify_btn = QPushButton("Verificar Ahora")
        self.verify_btn.setObjectName("PrimaryBtn")
        self.verify_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.verify_btn.clicked.connect(self._on_verify_btn_clicked)

        self._top_row1.addWidget(self._nav_host, stretch=1)
        self._top_row1.addWidget(self._top_spacer)
        self._top_row1.addWidget(self.verify_btn)
        top_outer.addLayout(self._top_row1)

        self._top_row2 = QHBoxLayout()
        self._top_row2.setSpacing(4)
        top_outer.addLayout(self._top_row2)

        root_layout.addWidget(top_bar)

        # Inline non-blocking sync progress bar + toast banner
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        root_layout.addWidget(self.progress_bar)

        self.toast_frame = QFrame()
        self.toast_frame.setObjectName("ToastBanner")
        toast_lay = QHBoxLayout(self.toast_frame)
        toast_lay.setContentsMargins(16, 8, 16, 8)
        self.toast_label = QLabel("")
        self.toast_label.setWordWrap(True)
        toast_lay.addWidget(self.toast_label, stretch=1)
        self.toast_undo_btn = QPushButton("Deshacer")
        self.toast_undo_btn.setObjectName("PrimaryBtn")
        self.toast_undo_btn.clicked.connect(self._on_toast_action_clicked)
        self.toast_undo_btn.hide()
        toast_lay.addWidget(self.toast_undo_btn)
        close_toast = QPushButton("Cerrar")
        close_toast.clicked.connect(self._hide_toast)
        toast_lay.addWidget(close_toast)
        self.toast_frame.hide()

        toast_wrapper = QVBoxLayout()
        toast_wrapper.setContentsMargins(20, 10, 20, 0)
        toast_wrapper.addWidget(self.toast_frame)
        root_layout.addLayout(toast_wrapper)

        # Stacked views
        self.stack = QStackedWidget()
        self.dashboard_view = DashboardView(self.coordinator)
        self.events_view = EventsView(self.coordinator)
        self.grades_view = GradesView(self.coordinator)
        self.activity_view = ActivityView(self.coordinator)
        self.settings_view = SettingsView(self.coordinator)
        self.developer_view = DeveloperView(self.coordinator)

        self._views: Dict[str, QWidget] = {
            "dashboard": self.dashboard_view,
            "events": self.events_view,
            "grades": self.grades_view,
            "activity": self.activity_view,
            "settings": self.settings_view,
            "developer": self.developer_view,
        }
        for view in self._views.values():
            self.stack.addWidget(view)

        root_layout.addWidget(self.stack, stretch=1)

    def _connect_signals(self) -> None:
        self.coordinator.sync_started.connect(self._on_sync_started)
        self.coordinator.sync_cancelling.connect(self._on_sync_cancelling)
        self.coordinator.sync_progress.connect(self._on_sync_progress)
        self.coordinator.sync_finished.connect(self._on_sync_finished)
        self.coordinator.preferences_changed.connect(self._on_preferences_changed)
        self.coordinator.auth_changed.connect(self._on_auth_changed)
        self.coordinator.toast_requested.connect(self.show_toast)
        self.coordinator.toast_action_requested.connect(self.show_toast_with_action)
        self.coordinator.open_url_requested.connect(lambda url: QDesktopServices.openUrl(QUrl(url)))
        self.dashboard_view.open_course_events.connect(self._jump_to_course_events)
        self.dashboard_view.open_course_grades.connect(self._jump_to_course_grades)
        self.dashboard_view.open_settings.connect(lambda: self._switch_tab("settings"))

    def set_tray_icon(self, tray_icon) -> None:
        self.tray = tray_icon
        self.coordinator.notifications.set_tray_icon(tray_icon)

    def _switch_tab(self, key: str) -> None:
        if key == "developer" and not self.coordinator.preferences.developer_mode:
            key = "events"
        widget = self._views[key]
        self.stack.setCurrentWidget(widget)
        for btn_key, btn in self._nav_buttons.items():
            btn.setProperty("active", btn_key == key)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if hasattr(widget, "refresh"):
            widget.refresh()

    def open_settings_tab(self, subtab: str = "app") -> None:
        self._switch_tab("settings")
        self.settings_view.open_subtab(subtab)

    def _sync_dev_tab_visibility(self) -> None:
        dev_enabled = self.coordinator.preferences.developer_mode
        self._nav_buttons["developer"].setVisible(dev_enabled)
        self._relayout_topbar(force=True)
        if not dev_enabled and self.stack.currentWidget() is self.developer_view:
            self._switch_tab("events")

    def _relayout_topbar(self, force: bool = False) -> None:
        threshold = 940 if self.coordinator.preferences.developer_mode else 840
        compact = self.width() < threshold
        if not force and compact == self._compact_topbar:
            return
        self._compact_topbar = compact

        self._top_row1.removeWidget(self._nav_host)
        self._top_row2.removeWidget(self._nav_host)
        self._top_row1.removeWidget(self._top_spacer)
        self._top_row1.removeWidget(self.verify_btn)

        if compact:
            self._top_row1.addWidget(self._top_spacer, stretch=1)
            self._top_row1.addWidget(self.verify_btn)
            self._top_row2.addWidget(self._nav_host, stretch=1)
        else:
            self._top_row1.addWidget(self._nav_host, stretch=1)
            self._top_row1.addWidget(self._top_spacer)
            self._top_row1.addWidget(self.verify_btn)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._relayout_topbar()
        self.coordinator.layout_manager.schedule_save()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self.coordinator.layout_manager.schedule_save()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self.coordinator.claim_leadership()
        elif event.type() == QEvent.Type.WindowStateChange:
            self.coordinator.layout_manager.schedule_save()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not event.spontaneous():
            self.coordinator.notify_window_opened_manually()

    def show_duplicate_instance_alert(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()
        self.coordinator.claim_leadership()
        self.coordinator.notify_window_opened_manually()
        self.show_toast(
            "warning",
            "La aplicación ya está en ejecución. Cierra la instancia anterior si deseas abrir una nueva.",
            auto_hide_ms=8000,
        )

    def _jump_to_course_events(self, course_id: int) -> None:
        self._switch_tab("events")
        self.events_view.focus_course(course_id)

    def _jump_to_course_grades(self, course_id: int) -> None:
        self._switch_tab("grades")
        self.grades_view.focus_course(course_id)

    def _apply_theme(self, theme_name: str) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_stylesheet(theme_name))
        self.dashboard_view.apply_theme(theme_name)
        self.events_view.apply_theme(theme_name)
        self.grades_view.apply_theme(theme_name)
        self.activity_view.apply_theme(theme_name)
        self.settings_view.apply_theme(theme_name)
        self.developer_view.apply_theme(theme_name)

    def _on_preferences_changed(self, prefs: AppPreferences) -> None:
        self._apply_theme(prefs.theme)
        self._sync_dev_tab_visibility()
        self.dashboard_view.refresh()
        self.events_view.refresh()
        self.grades_view.refresh()
        self.activity_view.refresh()
        self.settings_view.refresh()
        self.developer_view.refresh()

    def _on_auth_changed(self, _is_auth: bool, _username: str) -> None:
        self.settings_view.refresh()
        self.dashboard_view.refresh()
        self.events_view.refresh()
        self.grades_view.refresh()

    def _on_verify_btn_clicked(self) -> None:
        if self.coordinator.is_syncing():
            self.coordinator.cancel_sync()
        else:
            self.coordinator.trigger_sync(is_background=False)

    def _repolish_verify_btn(self) -> None:
        self.verify_btn.style().unpolish(self.verify_btn)
        self.verify_btn.style().polish(self.verify_btn)

    def _on_sync_started(self) -> None:
        self.verify_btn.setEnabled(True)
        self.verify_btn.setText("Detener")
        self.verify_btn.setObjectName("DangerBtn")
        self._repolish_verify_btn()
        self.progress_bar.show()

    def _on_sync_cancelling(self) -> None:
        self.verify_btn.setEnabled(False)
        self.verify_btn.setText("Deteniendo...")
        self.show_toast("info", "Deteniendo verificación...", auto_hide_ms=0)

    def _on_sync_progress(self, message: str) -> None:
        self.show_toast("info", message, auto_hide_ms=0)

    def _on_sync_finished(self, result: SyncResult) -> None:
        self.verify_btn.setEnabled(True)
        self.verify_btn.setText("Verificar Ahora")
        self.verify_btn.setObjectName("PrimaryBtn")
        self._repolish_verify_btn()
        self.progress_bar.hide()

        if result.cancelled:
            self.developer_view.refresh_logs()
            return

        self.dashboard_view.refresh()
        self.events_view.refresh()
        self.grades_view.refresh()
        self.activity_view.refresh()
        self.developer_view.refresh()

        if result.token_expired:
            self._switch_tab("settings")

    def show_toast(self, level: str, message: str, auto_hide_ms: int = 5500) -> None:
        self._toast_action_cb = None
        self.toast_undo_btn.hide()
        self._display_toast(level, message, auto_hide_ms)

    def show_toast_with_action(
        self,
        level: str,
        message: str,
        action_label: str,
        callback: Callable[[], None],
        auto_hide_ms: int = 10000,
    ) -> None:
        self._toast_action_cb = callback
        self.toast_undo_btn.setText(action_label)
        self.toast_undo_btn.show()
        self._display_toast(level, message, auto_hide_ms)

    def _display_toast(self, level: str, message: str, auto_hide_ms: int) -> None:
        palette = get_palette(self.coordinator.preferences.theme)
        color = palette.text
        if level == "success":
            color = palette.success
        elif level == "warning":
            color = palette.warning
        elif level == "error":
            color = palette.error
        self.toast_label.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.toast_label.setText(message)
        self.toast_frame.show()

        self._toast_timer.stop()
        if auto_hide_ms > 0:
            self._toast_timer.start(auto_hide_ms)

    def _on_toast_action_clicked(self) -> None:
        cb = self._toast_action_cb
        self._hide_toast()
        if callable(cb):
            cb()

    def _hide_toast(self) -> None:
        self._toast_timer.stop()
        self._toast_action_cb = None
        self.toast_undo_btn.hide()
        self.toast_frame.hide()

    def closeEvent(self, event) -> None:
        self.coordinator.layout_manager.save_now()
        if self.tray is not None and self.tray.isVisible():
            event.ignore()
            self.hide()
            return
        self.coordinator.shutdown()
        event.accept()
