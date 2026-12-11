"""Cross-platform per-user desktop installation, shortcuts, and auto-start integration."""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .logger import get_logger

logger = get_logger("desktop_integration")

DESKTOP_ID = "VerificadorNotas"
APP_DISPLAY_NAME = "Verificador de Notas UNETI"
APP_COMMENT = "Monitor de calificaciones, entregas y grupos UNETI"


@dataclass(frozen=True)
class RunningPackageInfo:
    package_kind: str  # "appimage" | "linux_bin" | "exe" | "source"
    is_portable: bool
    source_path: Optional[Path]
    system: str


@dataclass(frozen=True)
class InstallPaths:
    system: str
    install_dir: Path
    installed_binary: Path
    icon_dest: Path
    shortcut_path: Path
    autostart_path: Path


@dataclass(frozen=True)
class InstallStatus:
    package_info: RunningPackageInfo
    paths: InstallPaths
    is_installed: bool
    running_from_installed: bool
    needs_install_update: bool
    autostart_enabled: bool
    autostart_minimized: bool


def get_running_package_info(system: Optional[str] = None) -> RunningPackageInfo:
    """Detect whether the app is running as source, AppImage, Linux ELF, or Windows EXE."""
    sys_name = system or platform.system()
    appimage_env = os.environ.get("APPIMAGE")
    if appimage_env:
        return RunningPackageInfo(
            package_kind="appimage",
            is_portable=True,
            source_path=Path(appimage_env).expanduser().resolve(),
            system=sys_name,
        )
    if getattr(sys, "frozen", False):
        kind = "exe" if sys_name == "Windows" else "linux_bin"
        return RunningPackageInfo(
            package_kind=kind,
            is_portable=True,
            source_path=Path(sys.executable).expanduser().resolve(),
            system=sys_name,
        )
    return RunningPackageInfo(
        package_kind="source",
        is_portable=False,
        source_path=None,
        system=sys_name,
    )


def get_install_paths(
    system: Optional[str] = None,
    home: Optional[Path] = None,
    local_app_data: Optional[Path] = None,
    app_data: Optional[Path] = None,
    xdg_data_home: Optional[Path] = None,
    xdg_config_home: Optional[Path] = None,
    package_kind: Optional[str] = None,
) -> InstallPaths:
    """Resolve user-space install, shortcut, icon, and autostart paths without requiring elevation."""
    sys_name = system or platform.system()
    user_home = (home or Path.home()).expanduser()
    kind = package_kind or get_running_package_info(system=sys_name).package_kind

    if sys_name == "Windows":
        lad = (
            local_app_data
            or Path(os.environ.get("LOCALAPPDATA") or (user_home / "AppData" / "Local"))
        ).expanduser()
        ad = (
            app_data
            or Path(os.environ.get("APPDATA") or (user_home / "AppData" / "Roaming"))
        ).expanduser()
        install_dir = lad / "Programs" / DESKTOP_ID
        programs_dir = ad / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        return InstallPaths(
            system=sys_name,
            install_dir=install_dir,
            installed_binary=install_dir / f"{DESKTOP_ID}.exe",
            icon_dest=install_dir / f"{DESKTOP_ID}.ico",
            shortcut_path=programs_dir / f"{APP_DISPLAY_NAME}.lnk",
            autostart_path=programs_dir / "Startup" / f"{APP_DISPLAY_NAME}.lnk",
        )

    data_home = (
        xdg_data_home
        or Path(os.environ.get("XDG_DATA_HOME") or (user_home / ".local" / "share"))
    ).expanduser()
    config_home = (
        xdg_config_home
        or Path(os.environ.get("XDG_CONFIG_HOME") or (user_home / ".config"))
    ).expanduser()
    install_dir = user_home / ".local" / "bin"

    if kind == "appimage":
        bin_name = f"{DESKTOP_ID}.AppImage"
    elif kind == "linux_bin":
        bin_name = DESKTOP_ID
    else:
        appimage_target = install_dir / f"{DESKTOP_ID}.AppImage"
        bin_name = f"{DESKTOP_ID}.AppImage" if appimage_target.exists() else DESKTOP_ID

    return InstallPaths(
        system=sys_name,
        install_dir=install_dir,
        installed_binary=install_dir / bin_name,
        icon_dest=data_home / "icons" / "hicolor" / "256x256" / "apps" / f"{DESKTOP_ID}.png",
        shortcut_path=data_home / "applications" / f"{DESKTOP_ID}.desktop",
        autostart_path=config_home / "autostart" / f"{DESKTOP_ID}.desktop",
    )


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _files_differ(a: Path, b: Path) -> bool:
    try:
        if not a.exists() or not b.exists():
            return True
        if a.resolve() == b.resolve():
            return False
        if a.stat().st_size != b.stat().st_size:
            return True
        return _file_sha256(a) != _file_sha256(b)
    except OSError:
        return False


def _read_autostart_minimized(paths: InstallPaths) -> bool:
    if not paths.autostart_path.exists():
        return True
    if paths.system == "Windows":
        return True
    try:
        text = paths.autostart_path.read_text(encoding="utf-8", errors="ignore")
        for line in text.splitlines():
            if line.startswith("Exec="):
                return "--minimized" in line
    except OSError:
        pass
    return True


def get_install_status(
    package_info: Optional[RunningPackageInfo] = None,
    paths: Optional[InstallPaths] = None,
) -> InstallStatus:
    """Return a full snapshot of the app's local desktop installation and auto-start status."""
    pkg = package_info or get_running_package_info()
    resolved_paths = paths or get_install_paths(system=pkg.system, package_kind=pkg.package_kind)

    installed_bin = resolved_paths.installed_binary
    if not installed_bin.exists() and pkg.system != "Windows":
        alt = resolved_paths.install_dir / (
            DESKTOP_ID if installed_bin.name.endswith(".AppImage") else f"{DESKTOP_ID}.AppImage"
        )
        if alt.exists():
            installed_bin = alt
            resolved_paths = InstallPaths(
                system=resolved_paths.system,
                install_dir=resolved_paths.install_dir,
                installed_binary=alt,
                icon_dest=resolved_paths.icon_dest,
                shortcut_path=resolved_paths.shortcut_path,
                autostart_path=resolved_paths.autostart_path,
            )

    is_installed = installed_bin.exists()
    running_from_installed = bool(
        is_installed
        and pkg.source_path is not None
        and pkg.source_path.resolve() == installed_bin.resolve()
    )
    needs_update = bool(
        is_installed
        and pkg.is_portable
        and pkg.source_path is not None
        and not running_from_installed
        and _files_differ(pkg.source_path, installed_bin)
    )
    autostart_enabled = resolved_paths.autostart_path.exists()
    autostart_minimized = _read_autostart_minimized(resolved_paths)

    return InstallStatus(
        package_info=pkg,
        paths=resolved_paths,
        is_installed=is_installed,
        running_from_installed=running_from_installed,
        needs_install_update=needs_update,
        autostart_enabled=autostart_enabled,
        autostart_minimized=autostart_minimized,
    )


def _write_linux_desktop_file(
    desktop_path: Path,
    exec_line: str,
    icon_value: str,
    autostart: bool = False,
) -> None:
    desktop_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "[Desktop Entry]",
        "Version=1.0",
        "Type=Application",
        f"Name={APP_DISPLAY_NAME}",
        f"Comment={APP_COMMENT}",
        f"Exec={exec_line}",
        f"Icon={icon_value}",
        "Terminal=false",
        "StartupNotify=true",
        "X-GNOME-UsesNotifications=true",
        "Categories=Education;Utility;",
        f"StartupWMClass={DESKTOP_ID}",
    ]
    if autostart:
        lines.append("X-GNOME-Autostart-enabled=true")
    desktop_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(desktop_path, 0o644)
    except OSError:
        pass


def _create_windows_shortcut(
    lnk_path: Path,
    target_path: Path,
    arguments: str = "",
    description: str = APP_COMMENT,
    icon_path: Optional[Path] = None,
) -> None:
    """Create a standard Windows .lnk shortcut using pure Shell COM (no PowerShell/cmd/vbs)."""
    import ctypes
    from ctypes import POINTER, byref, c_int, c_uint, c_void_p, c_wchar_p, cast

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    def _guid(s: str) -> GUID:
        import uuid

        u = uuid.UUID(s)
        d4 = (ctypes.c_ubyte * 8)(*u.bytes[8:])
        return GUID(u.time_low, u.time_mid, u.time_hi_version, d4)

    clsid_shell_link = _guid("00021401-0000-0000-C000-000000000046")
    iid_ishell_link_w = _guid("000214F9-0000-0000-C000-000000000046")
    iid_ipersist_file = _guid("0000010b-0000-0000-C000-000000000046")

    ole32 = ctypes.windll.ole32
    hr_init = ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
    did_init = hr_init in (0, 1)

    shell_link = c_void_p()
    persist_file = c_void_p()
    try:
        hr = ole32.CoCreateInstance(
            byref(clsid_shell_link),
            None,
            1,  # CLSCTX_INPROC_SERVER
            byref(iid_ishell_link_w),
            byref(shell_link),
        )
        if hr != 0 or not shell_link:
            raise OSError(f"CoCreateInstance(IShellLinkW) failed with HRESULT 0x{hr & 0xFFFFFFFF:08X}")

        def _vtbl_fn(obj_ptr: c_void_p, index: int, restype, *argtypes):
            vtbl = cast(cast(obj_ptr, POINTER(c_void_p))[0], POINTER(c_void_p))
            proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
            return proto(vtbl[index])

        set_path = _vtbl_fn(shell_link, 20, ctypes.c_long, c_wchar_p)
        set_workdir = _vtbl_fn(shell_link, 9, ctypes.c_long, c_wchar_p)
        set_args = _vtbl_fn(shell_link, 11, ctypes.c_long, c_wchar_p)
        set_desc = _vtbl_fn(shell_link, 7, ctypes.c_long, c_wchar_p)
        set_icon = _vtbl_fn(shell_link, 17, ctypes.c_long, c_wchar_p, c_int)
        query_iface = _vtbl_fn(shell_link, 0, ctypes.c_long, POINTER(GUID), POINTER(c_void_p))

        set_path(shell_link, str(target_path))
        set_workdir(shell_link, str(target_path.parent))
        if arguments:
            set_args(shell_link, arguments)
        if description:
            set_desc(shell_link, description)
        if icon_path is not None and icon_path.exists():
            set_icon(shell_link, str(icon_path), 0)
        else:
            set_icon(shell_link, str(target_path), 0)

        hr_qi = query_iface(shell_link, byref(iid_ipersist_file), byref(persist_file))
        if hr_qi != 0 or not persist_file:
            raise OSError(f"QueryInterface(IPersistFile) failed with HRESULT 0x{hr_qi & 0xFFFFFFFF:08X}")

        save_fn = _vtbl_fn(persist_file, 6, ctypes.c_long, c_wchar_p, c_int)
        lnk_path.parent.mkdir(parents=True, exist_ok=True)
        hr_save = save_fn(persist_file, str(lnk_path), 1)
        if hr_save != 0:
            raise OSError(f"IPersistFile.Save failed with HRESULT 0x{hr_save & 0xFFFFFFFF:08X}")
    finally:
        if persist_file:
            vtbl_pf = cast(cast(persist_file, POINTER(c_void_p))[0], POINTER(c_void_p))
            ctypes.WINFUNCTYPE(c_uint, c_void_p)(vtbl_pf[2])(persist_file)
        if shell_link:
            vtbl_sl = cast(cast(shell_link, POINTER(c_void_p))[0], POINTER(c_void_p))
            ctypes.WINFUNCTYPE(c_uint, c_void_p)(vtbl_sl[2])(shell_link)
        if did_init:
            ole32.CoUninitialize()


def _copy_binary_atomic(src: Path, dest: Path, executable: bool) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() == dest.resolve():
        return
    tmp = dest.with_name(f".{dest.name}.installing")
    shutil.copy2(src, tmp)
    if executable:
        try:
            os.chmod(tmp, 0o755)
        except OSError:
            pass
    os.replace(tmp, dest)


def install_desktop_app(
    app_root: Path,
    package_info: Optional[RunningPackageInfo] = None,
    paths: Optional[InstallPaths] = None,
) -> InstallStatus:
    """Copy the current portable executable/AppImage to user install dir and register its menu shortcut.

    The original downloaded file is intentionally preserved intact.
    """
    pkg = package_info or get_running_package_info()
    if not pkg.is_portable or pkg.source_path is None:
        raise RuntimeError("La instalación directa solo está disponible en ejecutables portátiles o AppImage.")
    if not pkg.source_path.exists():
        raise FileNotFoundError(f"No se encontró el ejecutable origen: {pkg.source_path}")

    resolved_paths = paths or get_install_paths(system=pkg.system, package_kind=pkg.package_kind)
    resolved_paths.install_dir.mkdir(parents=True, exist_ok=True)

    # Copy executable (leaving original download intact)
    _copy_binary_atomic(
        pkg.source_path,
        resolved_paths.installed_binary,
        executable=(pkg.system != "Windows"),
    )

    # If switching between Linux binary and AppImage, clean up stale alternate binary
    if pkg.system != "Windows":
        other_name = (
            DESKTOP_ID
            if resolved_paths.installed_binary.name.endswith(".AppImage")
            else f"{DESKTOP_ID}.AppImage"
        )
        other_path = resolved_paths.install_dir / other_name
        if other_path.exists() and other_path != resolved_paths.installed_binary:
            try:
                other_path.unlink()
            except OSError:
                pass

    # Copy icon asset and create menu shortcut
    if pkg.system == "Windows":
        icon_src = app_root / "icon.ico"
        if icon_src.exists():
            shutil.copy2(icon_src, resolved_paths.icon_dest)
        _create_windows_shortcut(
            lnk_path=resolved_paths.shortcut_path,
            target_path=resolved_paths.installed_binary,
            arguments="",
            description=APP_COMMENT,
            icon_path=resolved_paths.icon_dest if resolved_paths.icon_dest.exists() else resolved_paths.installed_binary,
        )
    else:
        icon_src = app_root / "icon.png"
        if icon_src.exists():
            resolved_paths.icon_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(icon_src, resolved_paths.icon_dest)
            icon_value = str(resolved_paths.icon_dest)
        else:
            icon_value = DESKTOP_ID
        _write_linux_desktop_file(
            resolved_paths.shortcut_path,
            exec_line=f'"{resolved_paths.installed_binary}"',
            icon_value=icon_value,
            autostart=False,
        )

    # Refresh existing autostart entry if one already exists
    if resolved_paths.autostart_path.exists():
        minimized = _read_autostart_minimized(resolved_paths)
        set_autostart(True, minimized=minimized, package_info=pkg, paths=resolved_paths)

    logger.info(f"Aplicación instalada en {resolved_paths.installed_binary}")
    return get_install_status(package_info=pkg, paths=resolved_paths)


def set_autostart(
    enabled: bool,
    minimized: bool = True,
    package_info: Optional[RunningPackageInfo] = None,
    paths: Optional[InstallPaths] = None,
) -> InstallStatus:
    """Enable or disable per-user login auto-start for the installed desktop binary."""
    status = get_install_status(package_info=package_info, paths=paths)
    resolved_paths = status.paths

    if not enabled:
        if resolved_paths.autostart_path.exists():
            resolved_paths.autostart_path.unlink()
        logger.info("Inicio automático desactivado.")
        return get_install_status(package_info=status.package_info, paths=resolved_paths)

    if not status.is_installed:
        raise RuntimeError("Primero debe instalar la aplicación en el equipo para activar el inicio automático.")

    args = "--minimized" if minimized else ""
    if resolved_paths.system == "Windows":
        _create_windows_shortcut(
            lnk_path=resolved_paths.autostart_path,
            target_path=resolved_paths.installed_binary,
            arguments=args,
            description=APP_COMMENT,
            icon_path=resolved_paths.icon_dest if resolved_paths.icon_dest.exists() else resolved_paths.installed_binary,
        )
    else:
        exec_line = (
            f'"{resolved_paths.installed_binary}" --minimized'
            if minimized
            else f'"{resolved_paths.installed_binary}"'
        )
        icon_value = str(resolved_paths.icon_dest) if resolved_paths.icon_dest.exists() else DESKTOP_ID
        _write_linux_desktop_file(
            resolved_paths.autostart_path,
            exec_line=exec_line,
            icon_value=icon_value,
            autostart=True,
        )

    logger.info(f"Inicio automático activado (minimizado={minimized}).")
    return get_install_status(package_info=status.package_info, paths=resolved_paths)


def uninstall_desktop_app(
    package_info: Optional[RunningPackageInfo] = None,
    paths: Optional[InstallPaths] = None,
) -> InstallStatus:
    """Remove installed binary, menu shortcut, icon, and autostart entry without touching user data."""
    status = get_install_status(package_info=package_info, paths=paths)
    resolved_paths = status.paths

    for target in (
        resolved_paths.autostart_path,
        resolved_paths.shortcut_path,
        resolved_paths.icon_dest,
        resolved_paths.installed_binary,
    ):
        if target.exists():
            try:
                target.unlink()
            except OSError as exc:
                if resolved_paths.system == "Windows" and target == resolved_paths.installed_binary:
                    raise PermissionError(
                        "No se pudo eliminar el ejecutable mientras está en uso desde la carpeta instalada. "
                        "Cierre la aplicación y elimine la carpeta manualmente si lo desea."
                    ) from exc
                raise

    if resolved_paths.system == "Windows" and resolved_paths.install_dir.exists():
        try:
            if not any(resolved_paths.install_dir.iterdir()):
                resolved_paths.install_dir.rmdir()
        except OSError:
            pass

    logger.info("Instalación de escritorio eliminada (datos del usuario conservados).")
    return get_install_status(package_info=status.package_info, paths=resolved_paths)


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

    # Do not clobber a managed user-installed desktop shortcut from a source/portable launch
    if xdg_data_home is None:
        status = get_install_status()
        if status.is_installed and not status.running_from_installed:
            return status.paths.shortcut_path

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
        _write_linux_desktop_file(desktop_path, exec_line=exec_cmd, icon_value=icon_value)
        return desktop_path
    except OSError as exc:
        logger.debug(f"Could not install Linux desktop entry: {exc}")
        return None
