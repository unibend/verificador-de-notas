"""Unified desktop notification & chime dispatcher for Linux (Wayland/X11) and Windows."""

from __future__ import annotations

import platform
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import QObject, QUrl
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QSoundEffect
except ImportError:  # pragma: no cover - optional multimedia fallback
    QAudioOutput = None
    QMediaPlayer = None
    QSoundEffect = None

from ..core.logger import get_logger
from ..core.models import AppPreferences, ChangeEvent
from ..core.sound_engine import resolve_sound_file

logger = get_logger("notifications")


class NotificationManager(QObject):
    """Dispatches visible OS banners and washing-machine style chime alerts."""

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.tray_icon: Optional[QSystemTrayIcon] = None
        self._sound_effect = None
        self._media_player = None
        self._audio_output = None

    def set_tray_icon(self, tray_icon: QSystemTrayIcon) -> None:
        self.tray_icon = tray_icon

    @staticmethod
    def _find_icon_path() -> Optional[Path]:
        root = Path(__file__).resolve().parents[2]
        for name in ("icon.png", "icon.ico"):
            candidate = root / name
            if candidate.exists():
                return candidate
        return None

    def play_chime(self, prefs: Optional[AppPreferences] = None) -> bool:
        """Play the configured chime preset or imported melody without blocking UI."""
        active_prefs = prefs or AppPreferences()
        if not active_prefs.sound_enabled:
            return False

        try:
            audio_path = resolve_sound_file(
                active_prefs.sound_preset_id,
                active_prefs.custom_sound_path,
                active_prefs.sound_volume,
            )
        except Exception as exc:
            logger.warning(f"Failed to resolve chime sound file: {exc}")
            return False

        if not audio_path.exists():
            return False

        vol = max(0.0, min(1.0, active_prefs.sound_volume / 100.0))

        # Use QMediaPlayer for compressed formats (.ogg/.mp3/.flac) if available
        if audio_path.suffix.lower() != ".wav" and QMediaPlayer is not None and QAudioOutput is not None:
            try:
                if self._media_player is None:
                    self._audio_output = QAudioOutput(self)
                    self._media_player = QMediaPlayer(self)
                    self._media_player.setAudioOutput(self._audio_output)
                self._audio_output.setVolume(vol)
                self._media_player.setSource(QUrl.fromLocalFile(str(audio_path)))
                self._media_player.play()
                return True
            except Exception as exc:
                logger.warning(f"QMediaPlayer playback failed: {exc}")

        # Primary WAV playback via Qt QSoundEffect
        if audio_path.suffix.lower() == ".wav" and QSoundEffect is not None:
            try:
                if self._sound_effect is None:
                    self._sound_effect = QSoundEffect(self)
                self._sound_effect.setSource(QUrl.fromLocalFile(str(audio_path)))
                self._sound_effect.setVolume(vol)
                if self._sound_effect.status() != QSoundEffect.Status.Error:
                    self._sound_effect.play()
                    return True
            except Exception as exc:
                logger.warning(f"QSoundEffect playback failed: {exc}")

        # Linux CLI fallback (PipeWire / PulseAudio / ALSA)
        if platform.system() == "Linux":
            for cmd in (
                ["pw-play", str(audio_path)],
                ["paplay", str(audio_path)],
                ["aplay", "-q", str(audio_path)] if audio_path.suffix.lower() == ".wav" else None,
            ):
                if cmd and shutil.which(cmd[0]):
                    try:
                        subprocess.Popen(
                            cmd,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                        return True
                    except Exception:
                        continue

        QApplication.beep()
        return True

    def notify(
        self,
        title: str,
        message: str,
        is_error: bool = False,
        prefs: Optional[AppPreferences] = None,
        play_sound: bool = True,
    ) -> None:
        clean_title = (title or "Verificador de Notas UNETI")[:120]
        clean_msg = (message or "")[:400]

        if play_sound:
            self.play_chime(prefs)

        # On Linux, clean notify-send / org.freedesktop.Notifications delivers visible popup banners
        sent_banner = False
        if platform.system() == "Linux":
            icon_path = self._find_icon_path()
            if shutil.which("notify-send"):
                try:
                    cmd = [
                        "notify-send",
                        "-a",
                        "Verificador de Notas UNETI",
                        "-u",
                        "critical" if is_error else "normal",
                        "-t",
                        "8000",
                    ]
                    if icon_path is not None:
                        cmd.extend(["-i", str(icon_path)])
                    cmd.extend([clean_title, clean_msg])
                    res = subprocess.run(
                        cmd,
                        check=False,
                        shell=False,
                        capture_output=True,
                        text=True,
                        timeout=3,
                    )
                    sent_banner = res.returncode == 0
                    if not sent_banner:
                        logger.debug(f"notify-send returned {res.returncode}: {res.stderr.strip()}")
                except Exception as exc:
                    logger.warning(f"notify-send failed: {exc}")

            if not sent_banner and shutil.which("gdbus"):
                try:
                    urgency = 2 if is_error else 1
                    gdbus_cmd = [
                        "gdbus",
                        "call",
                        "--session",
                        "--dest",
                        "org.freedesktop.Notifications",
                        "--object-path",
                        "/org/freedesktop/Notifications",
                        "--method",
                        "org.freedesktop.Notifications.Notify",
                        "Verificador de Notas UNETI",
                        "0",
                        str(icon_path) if icon_path is not None else "",
                        clean_title,
                        clean_msg,
                        "[]",
                        f"{{'urgency': <byte {urgency}>}}",
                        "8000",
                    ]
                    res = subprocess.run(
                        gdbus_cmd,
                        check=False,
                        shell=False,
                        capture_output=True,
                        text=True,
                        timeout=3,
                    )
                    sent_banner = res.returncode == 0
                except Exception as exc:
                    logger.debug(f"gdbus notification failed: {exc}")

        if not sent_banner and self.tray_icon is not None:
            try:
                icon = (
                    QSystemTrayIcon.MessageIcon.Critical
                    if is_error
                    else QSystemTrayIcon.MessageIcon.Information
                )
                self.tray_icon.showMessage(clean_title, clean_msg, icon, 8000)
            except Exception as exc:
                logger.warning(f"Tray notification failed: {exc}")

    def notify_changes(
        self,
        changes: List[ChangeEvent],
        notify_grades: bool = True,
        notify_events: bool = True,
        prefs: Optional[AppPreferences] = None,
    ) -> None:
        filtered: List[ChangeEvent] = []
        for change in changes:
            if change.category.startswith("course_link_"):
                filtered.append(change)
            elif change.category.startswith("grade_") or change.category.startswith("course_"):
                if notify_grades:
                    filtered.append(change)
            elif change.category.startswith("event_"):
                if notify_events:
                    filtered.append(change)

        if not filtered:
            return

        if len(filtered) == 1:
            c = filtered[0]
            self.notify("Actualización UNETI", c.summary_text(), prefs=prefs, play_sound=True)
            return

        preview = "\n".join(f"• {c.summary_text()}" for c in filtered[:4])
        if len(filtered) > 4:
            preview += f"\n… y {len(filtered) - 4} cambio(s) más."
        self.notify(f"{len(filtered)} actualizaciones en UNETI", preview, prefs=prefs, play_sound=True)
