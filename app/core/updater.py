"""GitHub Releases update checker and AV-safe user-space OTA updater."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import __version__
from .desktop_integration import DESKTOP_ID, get_install_status
from .logger import get_logger
from .paths import get_app_data_dir

try:
    import requests as _requests
except ImportError:  # pragma: no cover - fallback when requests isn't installed
    _requests = None

logger = get_logger("updater")

GITHUB_REPO = "unibend/verificador-de-notas"
GITHUB_LATEST_RELEASE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"

_SEMVER_RE = re.compile(r"^\s*v?(\d+)\.(\d+)\.(\d+)(?:[-+._].*)?$")


class UpdateCancelledError(Exception):
    """Raised when an OTA download is cancelled."""


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    download_url: str
    size: int


@dataclass(frozen=True)
class UpdateCheckResult:
    success: bool
    current_version: str
    latest_version: str = ""
    update_available: bool = False
    release_url: str = GITHUB_RELEASES_PAGE_URL
    release_notes: str = ""
    asset: Optional[ReleaseAsset] = None
    checksum_asset: Optional[ReleaseAsset] = None
    error_message: str = ""
    can_apply_ota: bool = False


def get_updates_dir() -> Path:
    d = get_app_data_dir() / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def parse_version(tag: str) -> Tuple[int, int, int]:
    """Parse semantic version tag like 'v4.2.1' or '4.2.1' into a 3-tuple."""
    m = _SEMVER_RE.match(str(tag or ""))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def is_newer_version(latest_tag: str, current_version: str = __version__) -> bool:
    latest = parse_version(latest_tag)
    current = parse_version(current_version)
    if latest == (0, 0, 0):
        return False
    return latest > current


def _find_checksum_asset(assets: List[Dict[str, Any]], asset_name: str) -> Optional[ReleaseAsset]:
    lower_asset = asset_name.lower()
    for a in assets:
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        if not name or not url:
            continue
        lname = name.lower()
        if lname in (f"{lower_asset}.sha256", "sha256sums.txt", "sha256sums"):
            return ReleaseAsset(name=name, download_url=url, size=int(a.get("size") or 0))
    return None


def select_release_asset(
    assets: List[Dict[str, Any]],
    package_kind: str,
    system: Optional[str] = None,
) -> Tuple[Optional[ReleaseAsset], Optional[ReleaseAsset]]:
    """Choose the matching binary asset and optional checksum file for the running flavor."""
    sys_name = system or platform.system()
    candidates: List[ReleaseAsset] = []

    for raw in assets:
        name = str(raw.get("name") or "")
        url = str(raw.get("browser_download_url") or "")
        size = int(raw.get("size") or 0)
        if not name or not url:
            continue
        lname = name.lower()
        if lname.endswith((".sha256", ".sig", ".asc", ".txt")):
            continue

        if package_kind == "exe" or (package_kind == "source" and sys_name == "Windows"):
            if lname.endswith(".exe"):
                candidates.append(ReleaseAsset(name=name, download_url=url, size=size))
        elif package_kind == "appimage":
            if lname.endswith(".appimage"):
                candidates.append(ReleaseAsset(name=name, download_url=url, size=size))
        elif package_kind == "linux_bin" or (package_kind == "source" and sys_name != "Windows"):
            if lname.endswith((".exe", ".appimage", ".deb", ".rpm", ".zip", ".tar.gz", ".dmg")):
                continue
            if "verificador" in lname:
                candidates.append(ReleaseAsset(name=name, download_url=url, size=size))

    if not candidates and package_kind == "source" and sys_name != "Windows":
        # Prefer AppImage as fallback reference link for source Linux runs
        for raw in assets:
            name = str(raw.get("name") or "")
            url = str(raw.get("browser_download_url") or "")
            if name.lower().endswith(".appimage") and url:
                candidates.append(ReleaseAsset(name=name, download_url=url, size=int(raw.get("size") or 0)))

    if not candidates:
        return None, None

    chosen = candidates[0]
    checksum = _find_checksum_asset(assets, chosen.name)
    return chosen, checksum


def _http_get_json(url: str, timeout: int = 12) -> Dict[str, Any]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{DESKTOP_ID}/{__version__}",
    }
    if _requests is not None:
        resp = _requests.get(url, headers=headers, timeout=timeout, verify=True)
        resp.raise_for_status()
        data = resp.json()
        return data if isinstance(data, dict) else {}

    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else {}


def _http_get_text(url: str, timeout: int = 10) -> str:
    headers = {"User-Agent": f"{DESKTOP_ID}/{__version__}"}
    if _requests is not None:
        resp = _requests.get(url, headers=headers, timeout=timeout, verify=True)
        resp.raise_for_status()
        return resp.text
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def check_latest_release(
    current_version: str = __version__,
    api_url: str = GITHUB_LATEST_RELEASE_URL,
) -> UpdateCheckResult:
    """Query GitHub Releases latest endpoint and determine whether an OTA update is available."""
    status = get_install_status()
    pkg = status.package_info
    try:
        payload = _http_get_json(api_url)
    except Exception as exc:
        return UpdateCheckResult(
            success=False,
            current_version=current_version,
            error_message=f"No se pudo consultar actualizaciones en GitHub: {exc}",
        )

    tag = str(payload.get("tag_name") or "").strip()
    html_url = str(payload.get("html_url") or GITHUB_RELEASES_PAGE_URL)
    notes = str(payload.get("body") or "").strip()
    assets = payload.get("assets") if isinstance(payload.get("assets"), list) else []

    asset, checksum = select_release_asset(assets, pkg.package_kind, system=pkg.system)
    newer = is_newer_version(tag, current_version)
    can_ota = bool(newer and pkg.is_portable and asset is not None)

    return UpdateCheckResult(
        success=True,
        current_version=current_version,
        latest_version=tag.lstrip("v"),
        update_available=newer,
        release_url=html_url,
        release_notes=notes,
        asset=asset,
        checksum_asset=checksum,
        can_apply_ota=can_ota,
    )


def _parse_expected_sha256(text: str, asset_name: str) -> Optional[str]:
    for line in text.splitlines():
        parts = line.strip().split()
        if not parts:
            continue
        digest = parts[0].lower()
        if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
            if len(parts) == 1 or parts[-1].lstrip("*./").lower() == asset_name.lower():
                return digest
    return None


def verify_binary_payload(path: Path, package_kind: str, expected_sha256: Optional[str] = None, min_bytes: int = 1024) -> None:
    """Validate non-empty size, platform executable magic bytes, and optional SHA-256."""
    if not path.exists():
        raise ValueError("El archivo descargado no existe.")
    size = path.stat().st_size
    if size < min_bytes:
        raise ValueError("El archivo descargado está incompleto o corrupto.")

    with path.open("rb") as fh:
        header = fh.read(4)
    if package_kind == "exe" and not header.startswith(b"MZ"):
        raise ValueError("El archivo descargado no es un ejecutable de Windows válido.")
    if package_kind in ("linux_bin", "appimage") and header != b"\x7fELF":
        raise ValueError("El archivo descargado no es un binario Linux/AppImage válido.")

    if expected_sha256:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        actual = h.hexdigest().lower()
        if actual != expected_sha256.lower():
            raise ValueError("La verificación SHA-256 del archivo descargado falló.")


def download_and_verify_update(
    result: UpdateCheckResult,
    staging_dir: Optional[Path] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    min_bytes: int = 262_144,
) -> Path:
    """Download the matching release asset cleanly, verify integrity, and return staged path."""
    if not result.asset:
        raise ValueError("La versión publicada no incluye un binario compatible para este sistema.")

    pkg_kind = get_install_status().package_info.package_kind
    target_dir = staging_dir or get_updates_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(result.asset.name).name
    part_path = target_dir / f"{safe_name}.part"
    final_path = target_dir / f"staged_{safe_name}"

    expected_sha: Optional[str] = None
    if result.checksum_asset is not None:
        try:
            checksum_text = _http_get_text(result.checksum_asset.download_url)
            expected_sha = _parse_expected_sha256(checksum_text, safe_name)
        except Exception as exc:
            logger.debug(f"Checksum fetch skipped: {exc}")

    headers = {"User-Agent": f"{DESKTOP_ID}/{__version__}"}
    total_bytes = int(result.asset.size or 0)
    downloaded = 0

    try:
        if _requests is not None:
            with _requests.get(
                result.asset.download_url, headers=headers, stream=True, timeout=30, verify=True
            ) as resp:
                resp.raise_for_status()
                if not total_bytes:
                    total_bytes = int(resp.headers.get("Content-Length") or 0)
                with part_path.open("wb") as out:
                    for chunk in resp.iter_content(chunk_size=65536):
                        if cancel_event is not None and cancel_event.is_set():
                            raise UpdateCancelledError("Actualización cancelada por el usuario.")
                        if not chunk:
                            continue
                        out.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb:
                            progress_cb(downloaded, total_bytes)
        else:
            req = urllib.request.Request(result.asset.download_url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=30) as resp:
                if not total_bytes:
                    total_bytes = int(resp.headers.get("Content-Length") or 0)
                with part_path.open("wb") as out:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise UpdateCancelledError("Actualización cancelada por el usuario.")
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out.write(chunk)
                        downloaded += len(chunk)
                        if progress_cb:
                            progress_cb(downloaded, total_bytes)

        verify_binary_payload(part_path, pkg_kind, expected_sha256=expected_sha, min_bytes=min_bytes)
        os.replace(part_path, final_path)
        if platform.system() != "Windows":
            os.chmod(final_path, 0o755)
        return final_path
    except Exception:
        if part_path.exists():
            try:
                part_path.unlink()
            except OSError:
                pass
        raise


def launch_ota_replacement(
    staged_binary: Path,
    target_binary: Path,
    relaunch_args: Optional[List[str]] = None,
) -> None:
    """Apply an OTA binary replacement without shell/batch droppers and spawn the updated app."""
    extra = list(relaunch_args or [])
    system = platform.system()

    if system != "Windows":
        target_binary.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(staged_binary, 0o755)
        os.replace(staged_binary, target_binary)
        env = os.environ.copy()
        if str(target_binary).lower().endswith(".appimage"):
            env.pop("APPIMAGE", None)
        subprocess.Popen(
            [str(target_binary), *extra],
            start_new_session=True,
            close_fds=True,
            env=env,
        )
        return

    # Windows: hand off swap directly to the newly downloaded binary (no cmd/powershell/vbs)
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    cmd = [
        str(staged_binary),
        "--complete-update",
        str(target_binary),
        str(os.getpid()),
        *extra,
    ]
    subprocess.Popen(cmd, creationflags=flags, close_fds=True)


def _wait_for_pid_exit(pid: int, timeout_s: float = 15.0) -> None:
    if pid <= 0:
        return
    if platform.system() == "Windows":
        import ctypes

        synchronize = 0x00100000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(synchronize, False, int(pid))
        if handle:
            try:
                kernel32.WaitForSingleObject(handle, int(timeout_s * 1000))
            finally:
                kernel32.CloseHandle(handle)
        return

    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(0.1)


def complete_windows_update(
    target_path: Path,
    old_pid: int,
    extra_args: Optional[List[str]] = None,
    current_exe: Optional[Path] = None,
) -> int:
    """Invoked by staged binary via --complete-update to overwrite target and relaunch."""
    staged = (current_exe or Path(sys.executable)).resolve()
    _wait_for_pid_exit(old_pid, timeout_s=15.0)

    target_path.parent.mkdir(parents=True, exist_ok=True)
    last_err: Optional[Exception] = None
    for _ in range(25):
        try:
            tmp_target = target_path.with_name(f".{target_path.name}.ota")
            shutil.copy2(staged, tmp_target)
            os.replace(tmp_target, target_path)
            last_err = None
            break
        except OSError as exc:
            last_err = exc
            time.sleep(0.25)

    if last_err is not None:
        logger.error(f"OTA Windows file swap failed: {last_err}")
        return 1

    flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    cmd = [str(target_path), "--cleanup-staged", str(staged), *(extra_args or [])]
    if platform.system() == "Windows":
        subprocess.Popen(cmd, creationflags=flags, close_fds=True)
    else:
        subprocess.Popen(cmd, start_new_session=True, close_fds=True)
    return 0


def cleanup_staged_file(staged_path: Path) -> None:
    """Remove temporary staged update executable quietly after OTA relaunch."""
    for _ in range(10):
        if not staged_path.exists():
            return
        try:
            staged_path.unlink()
            return
        except OSError:
            time.sleep(0.2)
