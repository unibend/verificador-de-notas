"""Main GUI entry point for Verificador de Notas UNETI v4."""

from __future__ import annotations

import argparse
import platform
import sys
import threading
import time
from pathlib import Path

from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from app import __version__
from app.core.desktop_integration import (
    DESKTOP_ID,
    ensure_linux_desktop_entry,
    get_install_status,
)
from app.core.paths import get_app_data_dir
from app.core.updater import (
    cleanup_staged_file,
    complete_windows_update,
    launch_ota_replacement,
)
from app.ui.main_window import MainWindow
from app.ui.single_instance import SingleInstanceGuard
from app.ui.sync_coordinator import SyncCoordinator
from app.ui.tray_icon import SystemTrayIcon


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"Verificador de Notas UNETI v{__version__}")
    parser.add_argument("--mock", action="store_true", help="Iniciar usando el simulador Mock API")
    parser.add_argument("--dev", action="store_true", help="Activar Modo Desarrollador")
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="Iniciar minimizado en la bandeja del sistema (usado en arranque automático)",
    )
    parser.add_argument(
        "--allow-multi",
        action="store_true",
        help="Permitir abrir una instancia adicional usando elección de líder por último uso",
    )
    parser.add_argument(
        "--complete-update",
        nargs="+",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--cleanup-staged",
        type=str,
        default="",
        help=argparse.SUPPRESS,
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.complete_update:
        if len(args.complete_update) < 2:
            return 1
        target_str, old_pid_str, *extra_args = args.complete_update
        try:
            old_pid = int(old_pid_str)
        except ValueError:
            old_pid = 0
        return complete_windows_update(Path(target_str), old_pid, extra_args=extra_args)

    if args.cleanup_staged:
        threading.Thread(
            target=cleanup_staged_file,
            args=(Path(args.cleanup_staged),),
            daemon=True,
        ).start()

    if platform.system() == "Windows":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("uneti.VerificadorNotas.v4")
        except Exception:
            pass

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
    focus_install_tab = False
    if not args.allow_multi:
        if guard.try_probe_running():
            install_status = get_install_status()
            if not args.minimized and install_status.needs_install_update:
                reply = QMessageBox.question(
                    None,
                    "Verificador de Notas UNETI ya está abierto",
                    "Hay otra versión de Verificador de Notas UNETI ejecutándose en el equipo.\n\n"
                    "¿Deseas cerrarla para abrir esta copia e instalar o actualizar la aplicación?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes,
                )
                if reply == QMessageBox.StandardButton.Yes:
                    guard.try_request_shutdown()
                    bound = False
                    deadline = time.monotonic() + 4.5
                    while time.monotonic() < deadline:
                        app.processEvents()
                        if guard.start_server():
                            bound = True
                            break
                        time.sleep(0.15)
                    if not bound:
                        print("No se pudo cerrar la instancia anterior a tiempo.")
                        return 0
                    focus_install_tab = True
                else:
                    guard.try_notify_running()
                    return 0
            else:
                guard.try_notify_running()
                print("Verificador de Notas UNETI ya está en ejecución. Cierra la instancia anterior para abrir otra.")
                return 0
        else:
            guard.start_server()

    start_minimized = bool(args.minimized)
    coordinator = SyncCoordinator(
        force_mock=args.mock,
        force_dev=args.dev,
        launched_minimized=start_minimized,
    )
    window = MainWindow(coordinator)
    if focus_install_tab:
        window.open_settings_tab("app")

    guard.activate_requested.connect(window.show_duplicate_instance_alert)

    if start_minimized and not QSystemTrayIcon.isSystemTrayAvailable():
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline and not QSystemTrayIcon.isSystemTrayAvailable():
            app.processEvents()
            time.sleep(0.25)

    tray = None
    if QSystemTrayIcon.isSystemTrayAvailable():
        app.setQuitOnLastWindowClosed(False)
        tray = SystemTrayIcon(coordinator, window)
        window.set_tray_icon(tray)
        tray.show()
    else:
        app.setQuitOnLastWindowClosed(True)

    cleaned_up = {"done": False}

    def _cleanup_resources() -> None:
        if cleaned_up["done"]:
            return
        cleaned_up["done"] = True
        coordinator.layout_manager.save_now()
        guard.close()
        coordinator.shutdown()
        if tray is not None:
            tray.hide()

    def _on_ipc_shutdown() -> None:
        _cleanup_resources()
        app.quit()

    def _on_ota_restart_requested(staged_path: Path, target_path: Path) -> None:
        keep_minimized = start_minimized and not window.isVisible()
        _cleanup_resources()
        launch_ota_replacement(
            staged_path,
            target_path,
            relaunch_args=(["--minimized"] if keep_minimized else []),
        )
        app.quit()

    guard.shutdown_requested.connect(_on_ipc_shutdown)
    coordinator.ota_restart_requested.connect(_on_ota_restart_requested)

    if not start_minimized or tray is None:
        window.show()

    exit_code = app.exec()
    _cleanup_resources()
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
