"""System tray icon wired directly to the shared SyncCoordinator."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from .. import __version__
from .main_window import MainWindow
from .sync_coordinator import SyncCoordinator


class SystemTrayIcon(QSystemTrayIcon):
    """Minimal tray controller sharing SyncCoordinator with MainWindow."""

    def __init__(self, coordinator: SyncCoordinator, main_window: MainWindow, parent=None):
        super().__init__(parent)
        self.coordinator = coordinator
        self.main_window = main_window
        self.setToolTip(f"Verificador de Notas UNETI v{__version__}")

        self._setup_icon()
        self._setup_menu()

        self.coordinator.sync_started.connect(self._on_sync_started)
        self.coordinator.sync_cancelling.connect(self._on_sync_cancelling)
        self.coordinator.sync_finished.connect(self._on_sync_finished)
        self.activated.connect(self._on_activated)
        self.messageClicked.connect(self.show_main_window)

    def _setup_icon(self) -> None:
        root = Path(__file__).resolve().parents[2]
        for filename in ("icon.png", "icon.ico"):
            candidate = root / filename
            if candidate.exists():
                self.setIcon(QIcon(str(candidate)))
                return
        self.setIcon(QIcon.fromTheme("education-miscellaneous"))

    def _setup_menu(self) -> None:
        menu = QMenu()
        show_action = menu.addAction("Mostrar Ventana")
        show_action.triggered.connect(self.show_main_window)

        self.sync_action = menu.addAction("Verificar Ahora")
        self.sync_action.triggered.connect(self._on_sync_action_triggered)

        menu.addSeparator()

        quit_action = menu.addAction("Salir")
        quit_action.triggered.connect(self.quit_app)
        self.setContextMenu(menu)

    def _on_sync_action_triggered(self) -> None:
        if self.coordinator.is_syncing():
            self.coordinator.cancel_sync()
        else:
            self.coordinator.trigger_sync(is_background=False)

    def _on_sync_started(self) -> None:
        self.sync_action.setEnabled(True)
        self.sync_action.setText("Detener Verificación")

    def _on_sync_cancelling(self) -> None:
        self.sync_action.setEnabled(False)
        self.sync_action.setText("Deteniendo verificación...")

    def _on_sync_finished(self, _result) -> None:
        self.sync_action.setEnabled(True)
        self.sync_action.setText("Verificar Ahora")

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.main_window.isVisible():
                self.main_window.hide()
            else:
                self.show_main_window()
        elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            self._on_sync_action_triggered()

    def show_main_window(self) -> None:
        if self.main_window.isMinimized():
            self.main_window.showNormal()
        self.main_window.show()
        self.main_window.activateWindow()
        self.main_window.raise_()
        self.coordinator.notify_window_opened_manually()

    def quit_app(self) -> None:
        self.coordinator.layout_manager.save_now()
        self.coordinator.shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()
