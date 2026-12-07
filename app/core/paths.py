"""Platform-independent application directory resolution without Qt dependencies."""

from __future__ import annotations

import os
import platform
from pathlib import Path

APP_DIR_NAME = "VerificadorNotas"


def get_app_data_dir() -> Path:
    """Return the persistent user data directory for VerificadorNotas."""
    override = os.environ.get("VERIFICADOR_DATA_DIR")
    if override:
        base = Path(override).expanduser()
    else:
        system = platform.system()
        if system == "Windows":
            local_app_data = os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")
            base = Path(local_app_data) / APP_DIR_NAME
        elif system == "Darwin":
            base = Path.home() / "Library" / "Application Support" / APP_DIR_NAME
        else:
            xdg_data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
            base = Path(xdg_data) / APP_DIR_NAME

    base.mkdir(parents=True, exist_ok=True)
    return base


def get_db_path() -> Path:
    """Return path to the unified live SQLite database."""
    data_dir = get_app_data_dir() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "verificador_v4.db"


def get_mock_db_path() -> Path:
    """Return path to the isolated mock-mode SQLite database."""
    data_dir = get_app_data_dir() / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "verificador_mock_v4.db"


def get_logs_dir() -> Path:
    """Return path to the rotating log directory."""
    logs_dir = get_app_data_dir() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir


def get_dumps_dir() -> Path:
    """Return path to the raw API JSON dump directory."""
    dumps_dir = get_app_data_dir() / "dumps"
    dumps_dir.mkdir(parents=True, exist_ok=True)
    return dumps_dir


def get_sounds_dir() -> Path:
    """Return path to cached and user-imported notification melodies."""
    sounds_dir = get_app_data_dir() / "sounds"
    sounds_dir.mkdir(parents=True, exist_ok=True)
    return sounds_dir
