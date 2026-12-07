"""Main GUI entry point for Verificador de Notas UNETI v4."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from app import __version__
from app.core.desktop_integration import DESKTOP_ID, ensure_linux_desktop_entry
from app.core.paths import get_app_data_dir
from app.ui.main_window import MainWindow
from app.ui.single_instance import SingleInstanceGuard
from app.ui.sync_coordinator import SyncCoordinator
from app.ui.tray_icon import SystemTrayIcon


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"Verificador de Notas UNETI v{__version__}")
    parser.add_argument("--mock", action="store_true", help="Iniciar usando el simulador Mock API")
    parser.add_argument("--dev", action="store_true", help="Activar Modo Desarrollador")
    parser.add_argument(
        "--allow-multi",
        action="store_true",
        help="Permitir abrir una instancia adicional usando elección de líder por último uso",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    ensure_linux_desktop_entry(root)

    QGuiApplication.setDesktopFileName(DESKTOP_ID)
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Verificador de Notas UNETI")
    app.setApplicationDisplayName("Verificador de Notas UNETI")
    app.setDesktopFileName(DESKTOP_ID)
    app.setApplicationVersion(__version__)

    for icon_name in ("icon.png", "icon.ico"):
        icon_path = root / icon_name
        if icon_path.exists():
            app.setWindowIcon(QIcon(str(icon_path)))
            break

    guard = SingleInstanceGuard(get_app_data_dir())
    if not args.allow_multi:
        if guard.try_notify_running():
            print("Verificador de Notas UNETI ya está en ejecución. Cierra la instancia anterior para abrir otra.")
            return 0
        guard.start_server()

    coordinator = SyncCoordinator(force_mock=args.mock, force_dev=args.dev)
    window = MainWindow(coordinator)
    guard.activate_requested.connect(window.show_duplicate_instance_alert)

    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        app.setQuitOnLastWindowClosed(False)
        tray = SystemTrayIcon(coordinator, window)
        window.set_tray_icon(tray)
        tray.show()
    else:
        app.setQuitOnLastWindowClosed(True)

    window.show()
    exit_code = app.exec()
    guard.close()
    coordinator.shutdown()
    if tray is not None:
        tray.hide()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
