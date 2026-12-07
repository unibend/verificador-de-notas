"""Pure-Python sync orchestrator normalizing grades, assignments, quizzes, and calendar events."""

from __future__ import annotations

import html as _html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from .diff_engine import diff_snapshots
from .logger import get_logger
from .models import (
    Course,
    GradeItem,
    SyncResult,
    UpcomingEvent,
    classify_event_bucket,
    format_unix_timestamp,
)
from .moodle_client import MoodleAuthError, MoodleError, MoodleNetworkError, MoodleTransport
from .storage import StorageRepository

logger = get_logger("sync_service")

_CHANNEL_KEYWORDS = (
    "telegram",
    "whatsapp",
    "discord",
    "grupo",
    "canal",
    "enlace",
    "comuníc",
    "comunic",
    "síncron",
    "sincron",
    "chat",
    "meet",
    "zoom",
)

_ANCHOR_RE = re.compile(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", _html.unescape(raw))
    return re.sub(r"\s+", " ", cleaned).strip()


def _infer_platform(url: str, title: str = "") -> str:
    low = f"{url} {title}".lower()
    if "t.me" in low or "telegram" in low:
        return "Telegram"
    if "whatsapp.com" in low or "wa.me" in low or "whatsapp" in low:
        return "WhatsApp"
    if "discord.gg" in low or "discord.com" in low or "discord" in low:
        return "Discord"
    if "meet.google.com" in low or "google meet" in low:
        return "Google Meet"
    if "zoom.us" in low or "zoom" in low:
        return "Zoom"
    if "teams.microsoft" in low:
        return "Teams"
    return "Enlace de grupo"


_BARE_URL_RE = re.compile(r'https?://[^\s<>"\'\)]+|tg://[^\s<>"\'\)]+', re.IGNORECASE)


def _decode_block_config_value(raw_val: Any) -> str:
    """Unwrap Moodle block config values, which are often JSON-encoded string literals."""
    if raw_val is None:
        return ""
    if isinstance(raw_val, str):
        stripped = raw_val.strip()
        if stripped.startswith('"') and stripped.endswith('"'):
            try:
                decoded = json.loads(stripped)
                if isinstance(decoded, str):
                    return decoded
            except (ValueError, TypeError):
                pass
        return raw_val
    return str(raw_val)


def _extract_block_title_and_html(block: Dict[str, Any]) -> tuple[str, str]:
    contents = block.get("contents")
    if isinstance(contents, dict):
        title = _strip_html(str(contents.get("title") or ""))
        raw_html = str(contents.get("content") or "")
        if raw_html or title:
            return title, raw_html

    configs = block.get("configs")
    if isinstance(configs, list):
        cfg_map: Dict[str, str] = {}
        for entry in configs:
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("name") or "").strip().lower()
            if key:
                cfg_map[key] = _decode_block_config_value(entry.get("value"))
        title = _strip_html(cfg_map.get("title", ""))
        raw_html = cfg_map.get("text") or cfg_map.get("content") or ""
        return title, raw_html

    return "", ""


def extract_course_channel_info(blocks_payload: Dict[str, Any]) -> tuple[str, str, str]:
    """Extract (url, title, platform) from visible HTML communication blocks in a course."""
    candidates: List[tuple[int, str, str, str]] = []
    for block in blocks_payload.get("blocks", []):
        if not block.get("visible", True):
            continue
        bname = str(block.get("name") or "").lower()
        if bname and bname not in ("html", ""):
            continue

        title, raw_html = _extract_block_title_and_html(block)
        if not raw_html:
            continue

        plain_body = _strip_html(raw_html)
        searchable = f"{title} {plain_body}".lower()
        keyword_hits = sum(1 for kw in _CHANNEL_KEYWORDS if kw in searchable)

        found_anchor = False
        for raw_href, inner_html in _ANCHOR_RE.findall(raw_html):
            href = _html.unescape(raw_href).strip()
            if not href or href.startswith("#") or href.lower().startswith("javascript:"):
                continue
            if not href.lower().startswith(("http://", "https://", "tg://")):
                continue
            if "/pluginfile.php/" in href.lower():
                continue

            found_anchor = True
            anchor_text = _strip_html(inner_html)
            platform = _infer_platform(href, f"{title} {anchor_text}")
            score = keyword_hits * 10
            if platform != "Enlace de grupo":
                score += 20
            if score <= 0:
                continue
            label = title or anchor_text or platform
            candidates.append((score, href, label, platform))

        if not found_anchor and keyword_hits > 0:
            for raw_url in _BARE_URL_RE.findall(plain_body):
                href = _html.unescape(raw_url).strip().rstrip(".,;")
                if "/pluginfile.php/" in href.lower():
                    continue
                platform = _infer_platform(href, title)
                score = keyword_hits * 10 + (20 if platform != "Enlace de grupo" else 0)
                if score > 0:
                    candidates.append((score, href, title or platform, platform))

    if not candidates:
        return "", "", ""
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, best_url, best_title, best_platform = candidates[0]
    return best_url, best_title, best_platform


def _extract_module_due_from_contents(mod: Dict[str, Any]) -> Optional[int]:
    """Extract due/close/completion-expected timestamp from core_course_get_contents module."""
    dates = mod.get("dates")
    if isinstance(dates, list):
        preferred: List[int] = []
        fallback: List[int] = []
        for entry in dates:
            if not isinstance(entry, dict):
                continue
            ts = int(entry.get("timestamp") or 0)
            if ts <= 0:
                continue
            label = str(entry.get("label") or "").lower()
            if any(k in label for k in ("due", "cierre", "venc", "close", "entrega", "límite", "limite", "expect", "finaliz")):
                preferred.append(ts)
            elif not any(k in label for k in ("open", "abre", "apert")):
                fallback.append(ts)
        if preferred:
            return preferred[-1]
        if fallback:
            return fallback[-1]

    avail_until = int(mod.get("availableuntil") or 0)
    return avail_until if avail_until > 0 else None


class SyncService:
    """Orchestrates fetching, normalization, diffing, and SQLite persistence."""

    def __init__(self, repository: StorageRepository, transport: MoodleTransport):
        self.repository = repository
        self.transport = transport

    def set_transport(self, transport: MoodleTransport) -> None:
        self.transport = transport

    @staticmethod
    def extract_grade_items(course_name: str, course_id: int, payload: Dict[str, Any]) -> List[GradeItem]:
        items: List[GradeItem] = []
        for user_grade in payload.get("usergrades", []):
            for raw in user_grade.get("gradeitems", []):
                name = str(raw.get("itemname") or "").strip()
                if not name or name.lower() in {"none", "null"}:
                    continue
                graded_ts = raw.get("gradedategraded")
                items.append(
                    GradeItem(
                        course_name=course_name,
                        assignment_name=name,
                        grade=raw.get("graderaw"),
                        max_grade=raw.get("grademax"),
                        percentage=str(raw.get("percentageformatted") or ""),
                        grade_date=format_unix_timestamp(graded_ts, empty_label="") if graded_ts else "",
                        course_id=course_id,
                        item_id=raw.get("id"),
                    )
                )
        return items

    @staticmethod
    def _extract_submission_status(status_payload: Dict[str, Any]) -> str:
        last_attempt = status_payload.get("lastattempt")
        if isinstance(last_attempt, dict):
            submission = last_attempt.get("submission")
            if isinstance(submission, dict):
                raw_status = str(submission.get("status") or "").lower()
                if raw_status == "submitted":
                    return "submitted"
                if raw_status == "draft":
                    return "draft"
        return "pending"

    @staticmethod
    def normalize_events(
        course_lookup: Dict[int, str],
        assign_payload: Dict[str, Any],
        quiz_payload: Dict[str, Any],
        calendar_payload: Dict[str, Any],
        submission_map: Optional[Dict[int, str]] = None,
        now_ts: Optional[int] = None,
        glossary_payload: Optional[Dict[str, Any]] = None,
        forum_payload: Optional[List[Dict[str, Any]]] = None,
        workshop_payload: Optional[Dict[str, Any]] = None,
        lesson_payload: Optional[Dict[str, Any]] = None,
        course_contents_map: Optional[Dict[int, List[Dict[str, Any]]]] = None,
        completion_map: Optional[Dict[int, str]] = None,
        upcoming_calendar_payload: Optional[Dict[str, Any]] = None,
    ) -> List[UpcomingEvent]:
        ref_now = int(now_ts if now_ts is not None else time.time())
        sub_map = submission_map or {}
        comp_map = completion_map or {}
        events_by_uid: Dict[str, UpcomingEvent] = {}

        # 1. Assignments
        for course_entry in assign_payload.get("courses", []):
            cid = int(course_entry.get("id") or 0)
            cname = str(course_entry.get("fullname") or course_lookup.get(cid, f"Curso {cid}"))
            for a in course_entry.get("assignments", []):
                aid = int(a.get("id") or 0)
                cmid = int(a.get("cmid") or 0)
                uid = f"assign:{aid}"
                due_at = int(a.get("duedate") or 0) or None
                cutoff_at = int(a.get("cutoffdate") or 0) or None
                allow_from = int(a.get("allowsubmissionsfromdate") or 0) or None
                sub_status = sub_map.get(aid) or comp_map.get(cmid, "pending")
                url = (
                    f"https://www.uneti.edu.ve/campus/mod/assign/view.php?id={cmid}"
                    if cmid
                    else ""
                )
                events_by_uid[uid] = UpcomingEvent(
                    event_uid=uid,
                    course_id=cid,
                    course_name=cname,
                    title=str(a.get("name") or "Tarea sin título"),
                    event_type="assign",
                    due_at=due_at,
                    cutoff_at=cutoff_at,
                    allow_from_at=allow_from,
                    status=classify_event_bucket(due_at, sub_status, now=ref_now),
                    submission_status=sub_status,
                    url=url,
                    description=_strip_html(str(a.get("intro") or "")),
                    last_modified=int(a.get("timemodified") or 0),
                )

        # 2. Quizzes
        for q in quiz_payload.get("quizzes", []):
            qid = int(q.get("id") or 0)
            cid = int(q.get("course") or 0)
            cname = course_lookup.get(cid, f"Curso {cid}")
            uid = f"quiz:{qid}"
            due_at = int(q.get("timeclose") or 0) or None
            open_at = int(q.get("timeopen") or 0) or None
            cmid = int(q.get("coursemodule") or 0)
            sub_status = comp_map.get(cmid, "pending")
            url = (
                f"https://www.uneti.edu.ve/campus/mod/quiz/view.php?id={cmid}"
                if cmid
                else ""
            )
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=str(q.get("name") or "Cuestionario"),
                event_type="quiz",
                due_at=due_at,
                allow_from_at=open_at,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=url,
                description=_strip_html(str(q.get("intro") or "")),
                last_modified=int(q.get("timemodified") or 0),
            )

        # 3. Glossaries (mod_glossary_get_glossaries_by_courses)
        for g in (glossary_payload or {}).get("glossaries", []):
            gid = int(g.get("id") or 0)
            cid = int(g.get("course") or 0)
            cmid = int(g.get("coursemodule") or 0)
            due_at = int(g.get("assesstimefinish") or 0) or None
            if not due_at and cmid not in comp_map:
                # May still be enriched from course_contents dates or calendar below
                continue
            if not due_at:
                continue
            uid = f"glossary:{gid}"
            cname = course_lookup.get(cid, f"Curso {cid}")
            sub_status = comp_map.get(cmid, "pending")
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=str(g.get("name") or "Glosario"),
                event_type="glossary",
                due_at=due_at,
                allow_from_at=int(g.get("assesstimestart") or 0) or None,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=f"https://www.uneti.edu.ve/campus/mod/glossary/view.php?id={cmid}" if cmid else "",
                description=_strip_html(str(g.get("intro") or "")),
                last_modified=int(g.get("timemodified") or 0),
            )

        # 4. Forums (mod_forum_get_forums_by_courses)
        for f in (forum_payload or []):
            fid = int(f.get("id") or 0)
            cid = int(f.get("course") or 0)
            cmid = int(f.get("cmid") or 0)
            due_at = int(f.get("duedate") or 0) or None
            cutoff_at = int(f.get("cutoffdate") or 0) or None
            if not due_at:
                due_at = cutoff_at or (int(f.get("assesstimefinish") or 0) or None)
            if not due_at:
                continue
            uid = f"forum:{fid}"
            cname = course_lookup.get(cid, f"Curso {cid}")
            sub_status = comp_map.get(cmid, "pending")
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=str(f.get("name") or "Foro"),
                event_type="forum",
                due_at=due_at,
                cutoff_at=cutoff_at,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=f"https://www.uneti.edu.ve/campus/mod/forum/view.php?id={cmid}" if cmid else "",
                description=_strip_html(str(f.get("intro") or "")),
                last_modified=int(f.get("timemodified") or 0),
            )

        # 5. Workshops (mod_workshop_get_workshops_by_courses)
        for w in (workshop_payload or {}).get("workshops", []):
            wid = int(w.get("id") or 0)
            cid = int(w.get("course") or 0)
            cmid = int(w.get("coursemodule") or 0)
            due_at = int(w.get("submissionend") or 0) or int(w.get("assessmentend") or 0) or None
            if not due_at:
                continue
            uid = f"workshop:{wid}"
            cname = course_lookup.get(cid, f"Curso {cid}")
            sub_status = comp_map.get(cmid, "pending")
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=str(w.get("name") or "Taller"),
                event_type="workshop",
                due_at=due_at,
                cutoff_at=int(w.get("assessmentend") or 0) or None,
                allow_from_at=int(w.get("submissionstart") or 0) or None,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=f"https://www.uneti.edu.ve/campus/mod/workshop/view.php?id={cmid}" if cmid else "",
                description=_strip_html(str(w.get("intro") or "")),
                last_modified=int(w.get("timemodified") or 0),
            )

        # 6. Lessons (mod_lesson_get_lessons_by_courses)
        for l in (lesson_payload or {}).get("lessons", []):
            lid = int(l.get("id") or 0)
            cid = int(l.get("course") or 0)
            cmid = int(l.get("coursemodule") or 0)
            due_at = int(l.get("deadline") or 0) or None
            if not due_at:
                continue
            uid = f"lesson:{lid}"
            cname = course_lookup.get(cid, f"Curso {cid}")
            sub_status = comp_map.get(cmid, "pending")
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=str(l.get("name") or "Lección"),
                event_type="lesson",
                due_at=due_at,
                allow_from_at=int(l.get("available") or 0) or None,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=f"https://www.uneti.edu.ve/campus/mod/lesson/view.php?id={cmid}" if cmid else "",
                description=_strip_html(str(l.get("intro") or "")),
                last_modified=int(l.get("timemodified") or 0),
            )

        # 7. Course Contents fallback & completion enrichment (captures Moodle 4.x dates & completionexpected)
        for cid, sections in (course_contents_map or {}).items():
            cname = course_lookup.get(cid, f"Curso {cid}")
            for sec in sections:
                for mod in sec.get("modules", []):
                    modname = str(mod.get("modname") or "").lower()
                    instance_id = int(mod.get("instance") or 0)
                    cmid = int(mod.get("id") or 0)
                    if not modname or instance_id <= 0:
                        continue
                    uid = f"{modname}:{instance_id}"
                    due_at = _extract_module_due_from_contents(mod)
                    comp_state = comp_map.get(cmid)

                    if uid in events_by_uid:
                        existing = events_by_uid[uid]
                        if not existing.due_at and due_at:
                            existing.due_at = due_at
                        if not existing.url and mod.get("url"):
                            existing.url = str(mod["url"])
                        if existing.submission_status == "pending" and comp_state == "submitted":
                            existing.submission_status = "submitted"
                        existing.status = classify_event_bucket(
                            existing.due_at, existing.submission_status, now=ref_now
                        )
                        continue

                    if due_at is None:
                        continue

                    sub_status = comp_state or "pending"
                    ev_type = modname if modname in ("assign", "quiz", "glossary", "forum", "workshop", "lesson") else "calendar"
                    events_by_uid[uid] = UpcomingEvent(
                        event_uid=uid,
                        course_id=cid,
                        course_name=cname,
                        title=str(mod.get("name") or "Actividad"),
                        event_type=ev_type,
                        due_at=due_at,
                        status=classify_event_bucket(due_at, sub_status, now=ref_now),
                        submission_status=sub_status,
                        url=str(mod.get("url") or ""),
                        description=_strip_html(str(mod.get("description") or "")),
                        last_modified=0,
                    )

        # 8. Calendar Action Events + Upcoming Calendar View (preserving modulename types & deduplicating)
        combined_cal_events: List[Dict[str, Any]] = []
        combined_cal_events.extend(calendar_payload.get("events", []))
        combined_cal_events.extend((upcoming_calendar_payload or {}).get("events", []))

        for ev in combined_cal_events:
            comp = str(ev.get("component") or "calendar")
            modname = str(ev.get("modulename") or "").lower()
            if not modname and comp.startswith("mod_"):
                modname = comp[4:]
            instance_id = ev.get("instance") or ev.get("id")
            candidate_uid = f"{modname}:{instance_id}" if modname and instance_id else ""
            if candidate_uid and candidate_uid in events_by_uid:
                existing = events_by_uid[candidate_uid]
                if not existing.url and ev.get("url"):
                    existing.url = str(ev["url"])
                if not existing.due_at:
                    cal_due = int(ev.get("timestart") or ev.get("timesort") or 0) or None
                    if cal_due:
                        existing.due_at = cal_due
                        existing.status = classify_event_bucket(
                            existing.due_at, existing.submission_status, now=ref_now
                        )
                continue

            uid = candidate_uid or f"{comp}:{ev.get('id') or instance_id}"
            if uid in events_by_uid:
                continue
            cid = int(ev.get("courseid") or 0)
            cname = course_lookup.get(cid, "General UNETI" if cid == 0 else f"Curso {cid}")
            due_at = int(ev.get("timestart") or ev.get("timesort") or 0) or None
            ev_type = (
                modname
                if modname in ("assign", "quiz", "glossary", "forum", "workshop", "lesson")
                else "calendar"
            )
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=str(ev.get("name") or "Evento del curso"),
                event_type=ev_type,
                due_at=due_at,
                status=classify_event_bucket(due_at, "pending", now=ref_now),
                submission_status="pending",
                url=str(ev.get("url") or ""),
                description=_strip_html(str(ev.get("description") or "")),
                last_modified=int(ev.get("timemodified") or 0),
            )

        sorted_events = sorted(
            events_by_uid.values(),
            key=lambda e: (1 if not e.due_at else 0, e.due_at or 0, e.title.lower()),
        )
        return sorted_events

    def run_sync(
        self,
        token: str,
        progress_cb=None,
        now_ts: Optional[int] = None,
        leader_check: Optional[Callable[[], bool]] = None,
    ) -> SyncResult:
        """Execute a full sync cycle against the active MoodleTransport."""
        def report(msg: str) -> None:
            if progress_cb:
                progress_cb(msg)

        try:
            if leader_check is not None and not leader_check():
                return SyncResult(
                    success=False,
                    error_message="Instancia en espera: otra instancia más reciente tiene el liderazgo activo.",
                )

            report("Verificando conectividad con UNETI...")
            if not self.transport.check_connectivity():
                return SyncResult(
                    success=False,
                    error_message="No hay conexión a internet o el sitio de UNETI no está disponible.",
                    raw_dumps=self._flush_dumps(),
                )

            report("Validando sesión de usuario...")
            site_info = self.transport.get_site_info(token)
            userid = site_info.get("userid")
            if not userid:
                return SyncResult(
                    success=False,
                    error_message="No se pudo obtener el identificador de usuario.",
                    token_expired=True,
                    raw_dumps=self._flush_dumps(),
                )

            report("Obteniendo cursos inscritos...")
            raw_courses = self.transport.get_enrolled_courses(token, int(userid))
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            courses = [
                Course(
                    course_id=int(c["id"]),
                    fullname=str(c.get("fullname") or f"Curso {c['id']}"),
                    shortname=str(c.get("shortname") or ""),
                    last_synced=now_str,
                )
                for c in raw_courses
                if "id" in c
            ]
            course_lookup = {c.course_id: c.fullname for c in courses}
            course_ids = [c.course_id for c in courses]

            report("Descargando cursos, calificaciones y entregas en paralelo...")
            all_grades: List[GradeItem] = []
            course_contents_map: Dict[int, List[Dict[str, Any]]] = {}
            completion_map: Dict[int, str] = {}

            assign_payload: Dict[str, Any] = {}
            quiz_payload: Dict[str, Any] = {}
            glossary_payload: Dict[str, Any] = {}
            forum_payload: List[Dict[str, Any]] = []
            workshop_payload: Dict[str, Any] = {}
            lesson_payload: Dict[str, Any] = {}
            calendar_payload: Dict[str, Any] = {}
            upcoming_calendar_payload: Dict[str, Any] = {}
            submission_map: Dict[int, str] = {}

            uid_int = int(userid)
            ref_now = int(now_ts if now_ts is not None else time.time())

            def _safe_optional(fn, label: str, default):
                try:
                    return fn()
                except (MoodleAuthError, MoodleNetworkError):
                    raise
                except MoodleError as exc:
                    logger.debug(f"{label} skipped: {exc}")
                    return default

            with ThreadPoolExecutor(max_workers=5) as executor:
                course_futures = []
                for course in courses:
                    cid = course.course_id
                    cname = course.fullname
                    course_futures.append(
                        (
                            course,
                            executor.submit(self.transport.get_course_grades, token, cid, uid_int),
                            executor.submit(
                                _safe_optional,
                                lambda c=cid: self.transport.get_course_blocks(token, c),
                                f"core_block_get_course_blocks({cid})",
                                None,
                            ),
                            executor.submit(
                                _safe_optional,
                                lambda c=cid: self.transport.get_course_contents(token, c),
                                f"core_course_get_contents({cid})",
                                None,
                            ),
                            executor.submit(
                                _safe_optional,
                                lambda c=cid: self.transport.get_activities_completion_status(token, c, uid_int),
                                f"core_completion_get_activities_completion_status({cid})",
                                None,
                            ),
                        )
                    )

                assign_fut = (
                    executor.submit(
                        _safe_optional,
                        lambda: self.transport.get_assignments(token, course_ids),
                        "mod_assign_get_assignments",
                        {},
                    )
                    if course_ids
                    else None
                )
                quiz_fut = (
                    executor.submit(
                        _safe_optional,
                        lambda: self.transport.get_quizzes(token, course_ids),
                        "mod_quiz_get_quizzes_by_courses",
                        {},
                    )
                    if course_ids
                    else None
                )
                glossary_fut = (
                    executor.submit(
                        _safe_optional,
                        lambda: self.transport.get_glossaries(token, course_ids),
                        "mod_glossary_get_glossaries_by_courses",
                        {},
                    )
                    if course_ids
                    else None
                )
                forum_fut = (
                    executor.submit(
                        _safe_optional,
                        lambda: self.transport.get_forums(token, course_ids),
                        "mod_forum_get_forums_by_courses",
                        [],
                    )
                    if course_ids
                    else None
                )
                workshop_fut = (
                    executor.submit(
                        _safe_optional,
                        lambda: self.transport.get_workshops(token, course_ids),
                        "mod_workshop_get_workshops_by_courses",
                        {},
                    )
                    if course_ids
                    else None
                )
                lesson_fut = (
                    executor.submit(
                        _safe_optional,
                        lambda: self.transport.get_lessons(token, course_ids),
                        "mod_lesson_get_lessons_by_courses",
                        {},
                    )
                    if course_ids
                    else None
                )
                cal_fut = executor.submit(
                    _safe_optional,
                    lambda: self.transport.get_calendar_events(
                        token, timesort_from=max(0, ref_now - 14 * 86400), limitnum=50
                    ),
                    "core_calendar_get_action_events_by_timesort",
                    {},
                )
                upcoming_fut = executor.submit(
                    _safe_optional,
                    lambda: self.transport.get_calendar_upcoming_view(token),
                    "core_calendar_get_calendar_upcoming_view",
                    {},
                )

                # Wait for assignment list first so submission checks can run in parallel with remaining tasks
                sub_futures: List[tuple[int, Any]] = []
                if assign_fut is not None:
                    assign_payload = assign_fut.result() or {}
                    for course_entry in assign_payload.get("courses", []):
                        for a in course_entry.get("assignments", []):
                            aid = int(a.get("id") or 0)
                            if aid <= 0:
                                continue
                            sub_futures.append(
                                (
                                    aid,
                                    executor.submit(
                                        _safe_optional,
                                        lambda assign_id=aid: self.transport.get_assignment_submission_status(
                                            token, assign_id, uid_int
                                        ),
                                        f"mod_assign_get_submission_status({aid})",
                                        None,
                                    ),
                                )
                            )

                for course, grade_fut, block_fut, contents_fut, comp_fut in course_futures:
                    grade_payload = grade_fut.result()
                    all_grades.extend(
                        self.extract_grade_items(course.fullname, course.course_id, grade_payload)
                    )

                    blocks_payload = block_fut.result()
                    if blocks_payload:
                        url, title, platform = extract_course_channel_info(blocks_payload)
                        course.channel_url = url
                        course.channel_title = title
                        course.channel_platform = platform

                    contents_payload = contents_fut.result()
                    if contents_payload is not None:
                        course_contents_map[course.course_id] = contents_payload

                    comp_payload = comp_fut.result()
                    if comp_payload:
                        for st in comp_payload.get("statuses", []):
                            cmid = int(st.get("cmid") or 0)
                            if cmid > 0 and int(st.get("state") or 0) in (1, 2):
                                completion_map[cmid] = "submitted"

                for aid, sfut in sub_futures:
                    sub_payload = sfut.result()
                    if sub_payload is not None:
                        submission_map[aid] = self._extract_submission_status(sub_payload)

                if quiz_fut is not None:
                    quiz_payload = quiz_fut.result() or {}
                if glossary_fut is not None:
                    glossary_payload = glossary_fut.result() or {}
                if forum_fut is not None:
                    forum_payload = forum_fut.result() or []
                if workshop_fut is not None:
                    workshop_payload = workshop_fut.result() or {}
                if lesson_fut is not None:
                    lesson_payload = lesson_fut.result() or {}
                calendar_payload = cal_fut.result() or {}
                upcoming_calendar_payload = upcoming_fut.result() or {}

            events = self.normalize_events(
                course_lookup,
                assign_payload,
                quiz_payload,
                calendar_payload,
                submission_map=submission_map,
                now_ts=now_ts,
                glossary_payload=glossary_payload,
                forum_payload=forum_payload,
                workshop_payload=workshop_payload,
                lesson_payload=lesson_payload,
                course_contents_map=course_contents_map,
                completion_map=completion_map,
                upcoming_calendar_payload=upcoming_calendar_payload,
            )

            report("Comparando cambios con historial local...")
            is_initial = not self.repository.has_snapshot()
            prev_courses = self.repository.load_courses()
            prev_grades = self.repository.load_grades()
            prev_events = self.repository.load_events()

            changes = diff_snapshots(
                current_courses=courses,
                previous_courses=prev_courses,
                current_grades=all_grades,
                previous_grades=prev_grades,
                current_events=events,
                previous_events=prev_events,
                is_initial=is_initial,
            )

            if leader_check is not None and not leader_check():
                self.transport.pop_captured_dumps()
                return SyncResult(
                    success=False,
                    error_message="Sincronización omitida: otra instancia asumió el liderazgo.",
                )

            report("Guardando datos en SQLite...")
            self.repository.replace_courses_and_grades(courses, all_grades)
            self.repository.replace_events(events)
            self.repository.add_changes(changes)
            dumps = self._flush_dumps()

            return SyncResult(
                success=True,
                courses=courses,
                grades=all_grades,
                events=events,
                changes=changes,
                raw_dumps=dumps,
                is_initial_sync=is_initial,
                synced_at=now_str,
            )

        except MoodleAuthError as exc:
            return SyncResult(
                success=False,
                error_message=str(exc),
                token_expired=True,
                raw_dumps=self._flush_dumps(),
            )
        except MoodleNetworkError as exc:
            return SyncResult(
                success=False,
                error_message=str(exc),
                raw_dumps=self._flush_dumps(),
            )
        except Exception as exc:
            logger.exception("Unexpected error during sync")
            return SyncResult(
                success=False,
                error_message=f"Error inesperado durante la sincronización: {exc}",
                raw_dumps=self._flush_dumps(),
            )

    def _flush_dumps(self) -> List[Any]:
        dumps = self.transport.pop_captured_dumps()
        if dumps:
            self.repository.add_raw_dumps(dumps)
        return dumps
