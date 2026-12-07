"""Linux desktop entry and icon registration for reliable Wayland/X11 taskbar icons."""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path
from typing import Optional

from .logger import get_logger

logger = get_logger("desktop_integration")

DESKTOP_ID = "VerificadorNotas"


def ensure_linux_desktop_entry(
    app_root: Path,
    xdg_data_home: Optional[Path] = None,
) -> Optional[Path]:
    """Create or refresh ~/.local/share/applications/VerificadorNotas.desktop on Linux."""
    if platform.system() != "Linux":
        return None
    if os.environ.get("APPIMAGE"):
        return None
    if xdg_data_home is None and os.environ.get("VERIFICADOR_DATA_DIR"):
        return None

    data_home = xdg_data_home or Path(
        os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    ).expanduser()

    apps_dir = data_home / "applications"
    icons_dir = data_home / "icons" / "hicolor" / "256x256" / "apps"

    try:
        apps_dir.mkdir(parents=True, exist_ok=True)
        icons_dir.mkdir(parents=True, exist_ok=True)

        icon_src = app_root / "icon.png"
        icon_dest = icons_dir / f"{DESKTOP_ID}.png"
        if icon_src.exists():
            shutil.copy2(icon_src, icon_dest)
            icon_value = str(icon_dest)
        else:
            icon_value = DESKTOP_ID

        if getattr(sys, "frozen", False):
            exec_cmd = f'"{sys.executable}"'
        else:
            run_script = app_root / "run.py"
            target_script = run_script if run_script.exists() else (app_root / "main.py")
            exec_cmd = f'"{sys.executable}" "{target_script}"'

        desktop_path = apps_dir / f"{DESKTOP_ID}.desktop"
        content = (
            "[Desktop Entry]\n"
            "Version=1.0\n"
            "Type=Application\n"
            "Name=Verificador de Notas UNETI\n"
            "Comment=Monitor de calificaciones, entregas y grupos UNETI\n"
            f"Exec={exec_cmd}\n"
            f"Icon={icon_value}\n"
            "Terminal=false\n"
            "StartupNotify=true\n"
            "X-GNOME-UsesNotifications=true\n"
            "Categories=Education;Utility;\n"
            f"StartupWMClass={DESKTOP_ID}\n"
        )
        desktop_path.write_text(content, encoding="utf-8")
        return desktop_path
    except OSError as exc:
        logger.debug(f"Could not install Linux desktop entry: {exc}")
        return None
