"""Pure-Python washing-machine chime synthesizer, preset library, and WAV/MIDI/JSON importer."""

from __future__ import annotations

import json
import math
import shutil
import struct
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .paths import get_sounds_dir

SAMPLE_RATE = 22050

_NOTE_OFFSETS = {
    "C": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "F": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
}

# List of (midi_note_or_None, duration_ms)
MelodyNotes = List[Tuple[Optional[int], int]]

PRESET_MELODIES: Dict[str, Dict[str, Any]] = {
    "lavadora_clasica": {
        "label": "Campanilla Clásica (Lavadora)",
        "notes": [
            (72, 170),  # C5
            (76, 170),  # E5
            (79, 170),  # G5
            (84, 240),  # C6
            (79, 160),  # G5
            (84, 420),  # C6
        ],
    },
    "nocturno_suave": {
        "label": "Campana Suave",
        "notes": [
            (76, 210),  # E5
            (80, 210),  # G#5
            (83, 210),  # B5
            (88, 460),  # E6
        ],
    },
    "alegria": {
        "label": "Alegría (Beethoven)",
        "notes": [
            (76, 190),  # E5
            (76, 190),  # E5
            (77, 190),  # F5
            (79, 190),  # G5
            (79, 190),  # G5
            (77, 190),  # F5
            (76, 190),  # E5
            (74, 190),  # D5
            (72, 380),  # C5
        ],
    },
    "sinfonia_doble": {
        "label": "Clásica (Mozart)",
        "notes": [
            (79, 150),  # G5
            (74, 150),  # D5
            (79, 150),  # G5
            (74, 150),  # D5
            (79, 150),  # G5
            (74, 150),  # D5
            (79, 150),  # G5
            (83, 180),  # B5
            (86, 400),  # D6
        ],
    },
    "campana_corta": {
        "label": "Alerta Corta",
        "notes": [
            (81, 140),  # A5
            (88, 320),  # E6
        ],
    },
}


def midi_to_hz(midi_note: int) -> float:
    return 440.0 * (2.0 ** ((midi_note - 69) / 12.0))


def note_name_to_midi(token: str) -> Optional[int]:
    clean = (token or "").strip().upper()
    if not clean or clean in ("R", "REST", "PAUSE", "-", "0"):
        return None
    if clean.isdigit():
        val = int(clean)
        return val if 12 <= val <= 115 else None

    if len(clean) >= 2 and clean[1] in ("#", "B"):
        pitch_part = clean[:2]
        oct_part = clean[2:]
    else:
        pitch_part = clean[:1]
        oct_part = clean[1:]

    if pitch_part not in _NOTE_OFFSETS or not oct_part.lstrip("-").isdigit():
        raise ValueError(f"Nota musical no reconocida: '{token}'")
    octave = int(oct_part)
    midi = (octave + 1) * 12 + _NOTE_OFFSETS[pitch_part]
    if not (12 <= midi <= 115):
        raise ValueError(f"Nota fuera de rango MIDI: '{token}'")
    return midi


def parse_json_melody(raw_text: str) -> MelodyNotes:
    """Parse a JSON melody chart into a list of (midi_note | None, duration_ms)."""
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON inválido: {exc}") from exc

    tempo_bpm = 120
    if isinstance(data, dict):
        tempo_bpm = max(40, min(260, int(data.get("tempo_bpm") or 120)))
        raw_notes = data.get("notes")
    elif isinstance(data, list):
        raw_notes = data
    else:
        raise ValueError("El JSON debe contener una lista de notas o un objeto con la clave 'notes'.")

    if not isinstance(raw_notes, list) or not raw_notes:
        raise ValueError("La melodía JSON no contiene notas.")

    beat_ms = 60000.0 / tempo_bpm
    parsed: MelodyNotes = []

    for idx, entry in enumerate(raw_notes[:64]):
        midi_val: Optional[int] = None
        dur_ms = 220

        if isinstance(entry, (list, tuple)) and len(entry) >= 1:
            pitch = entry[0]
            midi_val = (
                int(pitch)
                if isinstance(pitch, (int, float)) and pitch > 0
                else (None if pitch in (0, None) else note_name_to_midi(str(pitch)))
            )
            if len(entry) >= 2:
                dur_ms = max(40, min(2500, int(entry[1])))
        elif isinstance(entry, dict):
            if "midi" in entry and entry["midi"] is not None:
                raw_m = int(entry["midi"])
                midi_val = raw_m if raw_m > 0 else None
            elif "note" in entry and entry["note"] is not None:
                midi_val = note_name_to_midi(str(entry["note"]))
            elif "pitch" in entry and entry["pitch"] is not None:
                midi_val = note_name_to_midi(str(entry["pitch"]))
            elif "freq" in entry and entry["freq"]:
                freq = float(entry["freq"])
                midi_val = int(round(69 + 12 * math.log2(max(20.0, freq) / 440.0)))

            if "duration_ms" in entry:
                dur_ms = max(40, min(2500, int(entry["duration_ms"])))
            elif "beats" in entry:
                dur_ms = max(40, min(2500, int(float(entry["beats"]) * beat_ms)))
        elif isinstance(entry, str):
            midi_val = note_name_to_midi(entry)
        else:
            raise ValueError(f"Formato inválido en la nota #{idx + 1}.")

        parsed.append((midi_val, dur_ms))

    if not any(n is not None for n, _ in parsed):
        raise ValueError("La melodía debe incluir al menos una nota audible.")
    return parsed


def _read_vlq(buf: bytes, pos: int) -> Tuple[int, int]:
    value = 0
    while pos < len(buf):
        byte = buf[pos]
        pos += 1
        value = (value << 7) | (byte & 0x7F)
        if not (byte & 0x80):
            break
    return value, pos


def parse_midi_melody(midi_bytes: bytes, max_notes: int = 48) -> MelodyNotes:
    """Pure-Python Standard MIDI File (SMF format 0/1) parser extracting lead chime notes."""
    if len(midi_bytes) < 14 or midi_bytes[:4] != b"MThd":
        raise ValueError("El archivo no tiene una cabecera MIDI válida (MThd).")

    header_len = struct.unpack(">I", midi_bytes[4:8])[0]
    _fmt, num_tracks, division = struct.unpack(">HHH", midi_bytes[8:14])
    if division & 0x8000 or division <= 0:
        ticks_per_beat = 480
    else:
        ticks_per_beat = division

    pos = 8 + header_len
    tempo_changes: List[Tuple[int, int]] = [(0, 500000)]  # (abs_tick, us_per_beat)
    note_events: List[Tuple[int, int, int]] = []  # (abs_tick, note, duration_ticks)

    for _ in range(num_tracks):
        if pos + 8 > len(midi_bytes) or midi_bytes[pos : pos + 4] != b"MTrk":
            break
        track_len = struct.unpack(">I", midi_bytes[pos + 4 : pos + 8])[0]
        track_end = min(len(midi_bytes), pos + 8 + track_len)
        cur = pos + 8
        abs_tick = 0
        running_status = 0
        active_notes: Dict[Tuple[int, int], int] = {}

        while cur < track_end:
            delta, cur = _read_vlq(midi_bytes, cur)
            abs_tick += delta
            if cur >= track_end:
                break

            status = midi_bytes[cur]
            if status < 0x80:
                if running_status == 0:
                    break
                status = running_status
            else:
                cur += 1
                if status < 0xF0:
                    running_status = status

            if status == 0xFF:
                if cur >= track_end:
                    break
                meta_type = midi_bytes[cur]
                cur += 1
                meta_len, cur = _read_vlq(midi_bytes, cur)
                meta_data = midi_bytes[cur : cur + meta_len]
                cur += meta_len
                if meta_type == 0x51 and len(meta_data) == 3:
                    us_per_beat = (meta_data[0] << 16) | (meta_data[1] << 8) | meta_data[2]
                    if us_per_beat > 0:
                        tempo_changes.append((abs_tick, us_per_beat))
                elif meta_type == 0x2F:
                    break
            elif status in (0xF0, 0xF7):
                sysex_len, cur = _read_vlq(midi_bytes, cur)
                cur += sysex_len
            else:
                ev_type = status & 0xF0
                channel = status & 0x0F
                if ev_type in (0xC0, 0xD0):
                    cur += 1
                elif cur + 2 <= track_end:
                    d1 = midi_bytes[cur]
                    d2 = midi_bytes[cur + 1]
                    cur += 2
                    if channel == 9:
                        continue  # Skip drum channel
                    if ev_type == 0x90 and d2 > 0:
                        active_notes[(channel, d1)] = abs_tick
                    elif ev_type == 0x80 or (ev_type == 0x90 and d2 == 0):
                        start_tick = active_notes.pop((channel, d1), None)
                        if start_tick is not None:
                            note_events.append((start_tick, d1, max(ticks_per_beat // 8, abs_tick - start_tick)))
                else:
                    break

        for (_ch, note_num), start_tick in active_notes.items():
            note_events.append((start_tick, note_num, ticks_per_beat // 2))

        pos = track_end

    if not note_events:
        raise ValueError("No se encontraron notas melódicas en el archivo MIDI.")

    # Sort by start tick and keep highest pitch if chords occur simultaneously
    note_events.sort(key=lambda item: (item[0], -item[1]))
    deduped: List[Tuple[int, int, int]] = []
    for tick, note_num, dur_ticks in note_events:
        if deduped and abs(tick - deduped[-1][0]) <= max(1, ticks_per_beat // 16):
            if note_num > deduped[-1][1]:
                deduped[-1] = (tick, note_num, dur_ticks)
            continue
        deduped.append((tick, note_num, dur_ticks))
        if len(deduped) >= max_notes:
            break

    tempo_changes.sort(key=lambda x: x[0])

    def ticks_to_ms(tick_delta: int, at_tick: int) -> int:
        us = tempo_changes[0][1]
        for t_tick, t_us in tempo_changes:
            if t_tick <= at_tick:
                us = t_us
            else:
                break
        return max(60, min(1800, int((tick_delta / ticks_per_beat) * (us / 1000.0))))

    melody: MelodyNotes = []
    for idx, (tick, note_num, dur_ticks) in enumerate(deduped):
        if idx > 0:
            prev_end = deduped[idx - 1][0] + deduped[idx - 1][2]
            gap_ticks = tick - prev_end
            if gap_ticks > ticks_per_beat // 8:
                melody.append((None, min(800, ticks_to_ms(gap_ticks, prev_end))))
        melody.append((note_num, ticks_to_ms(dur_ticks, tick)))
        if len(melody) >= max_notes:
            break
    return melody


def synthesize_melody_wav(
    notes: MelodyNotes,
    output_path: Path,
    volume: float = 0.8,
) -> Path:
    """Synthesize a washing-machine chime WAV with soft bell harmonics and decay envelopes."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    vol = max(0.05, min(1.0, float(volume)))

    # Pre-calculate total length with an extra 350ms ring-out tail
    total_ms = sum(max(40, dur) for _, dur in notes) + 380
    total_samples = int(SAMPLE_RATE * total_ms / 1000.0)
    mix_buf = [0.0] * total_samples

    cursor_sample = 0
    for midi_note, dur_ms in notes:
        step_samples = int(SAMPLE_RATE * max(40, dur_ms) / 1000.0)
        if midi_note is not None:
            freq = midi_to_hz(midi_note)
            ring_samples = int(SAMPLE_RATE * (max(120, dur_ms) + 260) / 1000.0)
            attack_samples = max(1, int(SAMPLE_RATE * 0.012))
            for i in range(ring_samples):
                idx = cursor_sample + i
                if idx >= total_samples:
                    break
                t = i / SAMPLE_RATE
                attack = min(1.0, i / attack_samples)
                decay = math.exp(-t * 5.2)
                env = attack * decay
                wave_val = (
                    0.72 * math.sin(2.0 * math.pi * freq * t)
                    + 0.20 * math.sin(2.0 * math.pi * (freq * 2.0) * t)
                    + 0.08 * math.sin(2.0 * math.pi * (freq * 3.0) * t)
                )
                mix_buf[idx] += wave_val * env * vol * 0.55
        cursor_sample += step_samples

    # Soft limiter & 16-bit PCM packing
    peak = max((abs(s) for s in mix_buf), default=1.0)
    scale = min(1.0, 0.92 / peak) if peak > 0.92 else 1.0
    pcm = bytearray()
    for s in mix_buf:
        val = max(-32767, min(32767, int(s * scale * 32767.0)))
        pcm.extend(struct.pack("<h", val))

    with wave.open(str(output_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(bytes(pcm))

    return output_path


def resolve_sound_file(preset_id: str, custom_sound_path: str = "", volume: int = 80) -> Path:
    """Return a ready-to-play audio file path for the selected preset or custom sound."""
    if preset_id == "custom" and custom_sound_path:
        candidate = Path(custom_sound_path)
        if candidate.exists():
            return candidate

    pid = preset_id if preset_id in PRESET_MELODIES else "lavadora_clasica"
    sounds_dir = get_sounds_dir()
    out_path = sounds_dir / f"preset_{pid}_v{max(0, min(100, int(volume)))}.wav"
    if not out_path.exists():
        notes = PRESET_MELODIES[pid]["notes"]
        synthesize_melody_wav(notes, out_path, volume=max(0.05, min(1.0, volume / 100.0)))
    return out_path


def import_custom_melody(source_path: str | Path, volume: int = 80) -> Path:
    """Import a .wav/.ogg/.mp3 audio file, .mid MIDI, or .json melody chart into app storage."""
    src = Path(source_path)
    if not src.exists() or not src.is_file():
        raise ValueError("El archivo seleccionado no existe.")

    ext = src.suffix.lower()
    sounds_dir = get_sounds_dir()
    vol_float = max(0.05, min(1.0, volume / 100.0))

    if ext == ".wav":
        try:
            with wave.open(str(src), "rb") as wf:
                if wf.getnframes() <= 0:
                    raise ValueError("El archivo WAV está vacío.")
        except wave.Error as exc:
            raise ValueError(f"Archivo WAV no válido: {exc}") from exc
        dest = sounds_dir / "custom_chime.wav"
        shutil.copy2(src, dest)
        return dest

    if ext in (".ogg", ".mp3", ".flac"):
        dest = sounds_dir / f"custom_audio{ext}"
        shutil.copy2(src, dest)
        return dest

    if ext == ".json":
        notes = parse_json_melody(src.read_text(encoding="utf-8"))
        dest = sounds_dir / "custom_chime.wav"
        return synthesize_melody_wav(notes, dest, volume=vol_float)

    if ext in (".mid", ".midi"):
        notes = parse_midi_melody(src.read_bytes())
        dest = sounds_dir / "custom_chime.wav"
        return synthesize_melody_wav(notes, dest, volume=vol_float)

    raise ValueError("Formato no soportado. Use archivos .wav, .ogg, .mp3, .mid o .json.")


def sample_json_melody_text() -> str:
    return json.dumps(
        {
            "name": "Mi Melodía UNETI",
            "tempo_bpm": 140,
            "notes": [
                {"note": "C5", "duration_ms": 170},
                {"note": "E5", "duration_ms": 170},
                {"note": "G5", "duration_ms": 170},
                {"note": "C6", "duration_ms": 380},
            ],
        },
        indent=2,
        ensure_ascii=False,
    )
