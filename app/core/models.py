"""Domain models, validation helpers, and formatting utilities for v4."""

from __future__ import annotations

import csv
import io
import re
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Any, Dict, List, Optional


MAX_COURSE_GRADE = 20.0

WEAK_PASSWORDS = frozenset({"123456", "password", "qwerty", "abc123", "admin"})
DANGEROUS_USERNAME_PATTERNS = (
    r'[<>"\';&|`$()]',
    r"(javascript|vbscript|onload|onerror)",
    r"(union|select|insert|delete|drop|create|alter)",
    r"(\.\./|\.\.\\)",
    r"[^\x20-\x7E]",
)


def validate_credentials(username: str, password: str) -> tuple[str, str]:
    """Validate Moodle login credentials and return stripped username & password."""
    clean_user = (username or "").strip()
    raw_pass = password or ""

    if not clean_user:
        raise ValueError("Por favor ingrese un nombre de usuario.")
    if not raw_pass:
        raise ValueError("Por favor ingrese una contraseña.")

    if len(clean_user) < 3 or len(clean_user) > 100:
        raise ValueError("El nombre de usuario debe tener entre 3 y 100 caracteres.")
    if len(raw_pass) < 6 or len(raw_pass) > 200:
        raise ValueError("La contraseña debe tener entre 6 y 200 caracteres.")

    if not re.match(r"^[a-zA-Z0-9._@-]+$", clean_user):
        raise ValueError("El nombre de usuario contiene caracteres no válidos para Moodle.")

    for pattern in DANGEROUS_USERNAME_PATTERNS:
        if re.search(pattern, clean_user, re.IGNORECASE):
            raise ValueError("El nombre de usuario contiene caracteres potencialmente peligrosos.")

    if raw_pass.lower() in WEAK_PASSWORDS:
        raise ValueError("La contraseña es demasiado común. Por favor use una contraseña más segura.")

    return clean_user, raw_pass


def format_unix_timestamp(ts: Optional[int | float | str], empty_label: str = "Sin fecha") -> str:
    """Format a Unix timestamp into local YYYY-MM-DD HH:MM."""
    if ts is None or ts == "" or ts == 0:
        return empty_label
    try:
        value = int(float(ts))
        if value <= 0:
            return empty_label
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError, OSError):
        return empty_label


def format_relative_countdown(due_at: Optional[int], now: Optional[int] = None) -> str:
    """Return a concise Spanish relative time string for an event due timestamp."""
    if not due_at or due_at <= 0:
        return "Sin fecha límite"
    ref = int(now if now is not None else time.time())
    delta = due_at - ref
    abs_delta = abs(delta)

    minutes = abs_delta // 60
    hours = abs_delta // 3600
    days = abs_delta // 86400

    if abs_delta < 60:
        span = "menos de 1 min"
    elif minutes < 60:
        span = f"{minutes} min"
    elif hours < 48:
        span = f"{hours} h"
    else:
        span = f"{days} días"

    if delta < 0:
        return f"Venció hace {span}"
    return f"En {span}"


def classify_event_bucket(
    due_at: Optional[int],
    submission_status: str = "",
    now: Optional[int] = None,
) -> str:
    """Classify an event into chronological temporal buckets."""
    if submission_status.lower() in {"submitted", "completed", "entregado"}:
        return "submitted"
    if not due_at or due_at <= 0:
        return "no_date"

    ref = int(now if now is not None else time.time())
    delta = due_at - ref
    if delta < 0:
        return "overdue"
    if delta <= 48 * 3600:
        return "due_soon"
    if delta <= 7 * 86400:
        return "this_week"
    return "upcoming"


@dataclass
class Course:
    course_id: int
    fullname: str
    shortname: str = ""
    last_synced: str = ""
    channel_url: str = ""
    channel_title: str = ""
    channel_platform: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class GradeItem:
    course_name: str
    assignment_name: str
    grade: Optional[float] = None
    max_grade: Optional[float] = None
    percentage: str = ""
    grade_date: str = ""
    course_id: Optional[int] = None
    item_id: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GradeItem":
        return cls(
            course_name=str(data.get("course_name", "")),
            assignment_name=str(data.get("assignment_name", "")),
            grade=data.get("grade"),
            max_grade=data.get("max_grade"),
            percentage=str(data.get("percentage", "")),
            grade_date=str(data.get("grade_date", "")),
            course_id=data.get("course_id"),
            item_id=data.get("item_id"),
        )


@dataclass
class UpcomingEvent:
    event_uid: str
    course_id: int
    course_name: str
    title: str
    event_type: str = "assign"  # assign | quiz | glossary | forum | workshop | lesson | calendar
    due_at: Optional[int] = None
    cutoff_at: Optional[int] = None
    allow_from_at: Optional[int] = None
    status: str = "upcoming"  # overdue | due_soon | this_week | upcoming | submitted | no_date
    submission_status: str = "pending"  # pending | submitted | draft | unknown
    url: str = ""
    description: str = ""
    last_modified: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UpcomingEvent":
        return cls(
            event_uid=str(data.get("event_uid", "")),
            course_id=int(data.get("course_id", 0)),
            course_name=str(data.get("course_name", "")),
            title=str(data.get("title", "")),
            event_type=str(data.get("event_type", "assign")),
            due_at=data.get("due_at"),
            cutoff_at=data.get("cutoff_at"),
            allow_from_at=data.get("allow_from_at"),
            status=str(data.get("status", "upcoming")),
            submission_status=str(data.get("submission_status", "pending")),
            url=str(data.get("url", "")),
            description=str(data.get("description", "")),
            last_modified=int(data.get("last_modified") or 0),
        )


@dataclass
class ChangeEvent:
    category: str  # grade_new | grade_updated | course_added | course_removed | event_new | event_removed | event_deadline_changed | event_status_changed | event_updated
    course_name: str
    title: str
    previous_value: str = ""
    new_value: str = ""
    detected_at: str = ""
    id: Optional[int] = None

    def summary_text(self) -> str:
        if self.category == "course_added":
            return f"Nuevo curso detectado: {self.course_name}"
        if self.category == "course_removed":
            return f"Curso removido: {self.course_name}"
        if self.category == "course_link_added":
            return f"Enlace de grupo agregado en {self.course_name}: {self.new_value}"
        if self.category == "course_link_updated":
            return f"Enlace de grupo actualizado en {self.course_name}: {self.previous_value} → {self.new_value}"
        if self.category == "course_link_removed":
            return f"Enlace de grupo removido en {self.course_name}"
        if self.category == "grade_new":
            return f"Nueva calificación en {self.course_name} · {self.title}: {self.new_value}"
        if self.category == "grade_updated":
            return f"Nota actualizada en {self.course_name} · {self.title}: {self.previous_value} → {self.new_value}"
        if self.category == "event_new":
            return f"Nueva entrega/evento en {self.course_name} · {self.title} ({self.new_value})"
        if self.category == "event_removed":
            return f"Entrega/evento removido en {self.course_name} · {self.title}"
        if self.category == "event_deadline_changed":
            return f"Fecha límite actualizada en {self.course_name} · {self.title}: {self.previous_value} → {self.new_value}"
        if self.category == "event_status_changed":
            return f"Estado cambiado en {self.course_name} · {self.title}: {self.previous_value} → {self.new_value}"
        return f"Actualización en {self.course_name} · {self.title}: {self.new_value}"


@dataclass
class RawApiDump:
    wsfunction: str
    transport_mode: str
    status: str
    latency_ms: float
    payload_json: str
    is_error: bool = False
    captured_at: str = ""
    id: Optional[int] = None


@dataclass
class AppPreferences:
    theme: str = "dark"  # dark | light
    auto_sync_enabled: bool = False
    sync_interval_minutes: int = 30
    notify_grades: bool = True
    notify_events: bool = True
    show_submitted_assignments: bool = True
    sound_enabled: bool = True
    sound_preset_id: str = "lavadora_clasica"
    custom_sound_path: str = ""
    sound_volume: int = 80
    developer_mode: bool = False
    use_mock_transport: bool = False
    active_username: str = ""
    dashboard_view_mode: str = "cards"  # cards | list
    auto_start_enabled: bool = False
    start_minimized_to_tray: bool = True
    auto_check_updates: bool = True
    last_update_check_ts: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AppPreferences":
        view_mode = data.get("dashboard_view_mode", "cards")
        return cls(
            theme=data.get("theme", "dark") if data.get("theme") in ("dark", "light") else "dark",
            auto_sync_enabled=bool(data.get("auto_sync_enabled", False)),
            sync_interval_minutes=max(1, min(1440, int(data.get("sync_interval_minutes", 30)))),
            notify_grades=bool(data.get("notify_grades", True)),
            notify_events=bool(data.get("notify_events", True)),
            show_submitted_assignments=bool(data.get("show_submitted_assignments", True)),
            sound_enabled=bool(data.get("sound_enabled", True)),
            sound_preset_id=str(data.get("sound_preset_id") or "lavadora_clasica"),
            custom_sound_path=str(data.get("custom_sound_path") or ""),
            sound_volume=max(0, min(100, int(data.get("sound_volume", 80)))),
            developer_mode=bool(data.get("developer_mode", False)),
            use_mock_transport=bool(data.get("use_mock_transport", False)),
            active_username=str(data.get("active_username", "")),
            dashboard_view_mode=view_mode if view_mode in ("cards", "list") else "cards",
            auto_start_enabled=bool(data.get("auto_start_enabled", False)),
            start_minimized_to_tray=bool(data.get("start_minimized_to_tray", True)),
            auto_check_updates=bool(data.get("auto_check_updates", True)),
            last_update_check_ts=max(0, int(data.get("last_update_check_ts") or 0)),
        )


@dataclass
class CourseGradeSummary:
    course_name: str
    course_id: Optional[int]
    total_achieved: float
    total_possible: float
    percentage: float
    graded_count: int
    total_count: int
    items: List[GradeItem] = field(default_factory=list)


@dataclass
class SyncResult:
    success: bool
    courses: List[Course] = field(default_factory=list)
    grades: List[GradeItem] = field(default_factory=list)
    events: List[UpcomingEvent] = field(default_factory=list)
    changes: List[ChangeEvent] = field(default_factory=list)
    raw_dumps: List[RawApiDump] = field(default_factory=list)
    error_message: str = ""
    token_expired: bool = False
    is_initial_sync: bool = False
    synced_at: str = ""
    cancelled: bool = False


def build_course_summaries(grades: List[GradeItem]) -> List[CourseGradeSummary]:
    """Group GradeItems by course and compute totals and percentages."""
    grouped: Dict[str, List[GradeItem]] = {}
    for item in grades:
        grouped.setdefault(item.course_name, []).append(item)

    summaries: List[CourseGradeSummary] = []
    for course_name, items in sorted(grouped.items(), key=lambda kv: kv[0].lower()):
        achieved = sum(float(i.grade) for i in items if i.grade is not None)
        possible = sum(float(i.max_grade) for i in items if i.grade is not None and i.max_grade is not None)
        if possible <= 0:
            possible = sum(float(i.max_grade) for i in items if i.max_grade is not None)
        graded_count = sum(1 for i in items if i.grade is not None)
        pct = min((achieved / possible * 100.0), 100.0) if possible > 0 else 0.0
        course_id = items[0].course_id if items else None
        summaries.append(
            CourseGradeSummary(
                course_name=course_name,
                course_id=course_id,
                total_achieved=achieved,
                total_possible=possible,
                percentage=pct,
                graded_count=graded_count,
                total_count=len(items),
                items=items,
            )
        )
    return summaries


def grades_to_csv_string(grades: List[GradeItem]) -> str:
    """Serialize grades to a UTF-8-BOM CSV string."""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow(["Curso", "Tarea", "Calificación", "Máximo", "Porcentaje", "Fecha"])
    for grade in grades:
        writer.writerow([
            grade.course_name,
            grade.assignment_name,
            grade.grade if grade.grade is not None else "Sin calificar",
            grade.max_grade if grade.max_grade is not None else "",
            grade.percentage,
            grade.grade_date,
        ])
    return buf.getvalue()
