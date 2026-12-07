"""System tray icon wired directly to the shared SyncCoordinator."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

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

        sync_action = menu.addAction("Verificar Ahora")
        sync_action.triggered.connect(lambda: self.coordinator.trigger_sync(is_background=False))

        menu.addSeparator()

        quit_action = menu.addAction("Salir")
        quit_action.triggered.connect(self.quit_app)
        self.setContextMenu(menu)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.main_window.isVisible():
                self.main_window.hide()
            else:
                self.show_main_window()
        elif reason == QSystemTrayIcon.ActivationReason.MiddleClick:
            self.coordinator.trigger_sync(is_background=False)

    def show_main_window(self) -> None:
        self.main_window.show()
        self.main_window.activateWindow()
        self.main_window.raise_()

    def quit_app(self) -> None:
        self.coordinator.layout_manager.save_now()
        self.coordinator.shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()
