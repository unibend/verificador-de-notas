"""Pure-Python sync orchestrator normalizing grades, assignments, quizzes, and calendar events."""

from __future__ import annotations

import html as _html
import json
import re
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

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
from .moodle_client import (
    MoodleAuthError,
    MoodleError,
    MoodleNetworkError,
    MoodleTransport,
    SyncCancelledError,
)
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


def _unescape_text(raw: Any, fallback: str = "") -> str:
    text = _html.unescape(str(raw or "")).strip()
    return text if text else fallback


def _extract_cmid_from_url(url: str) -> int:
    if not url or "/mod/" not in url:
        return 0
    try:
        parsed = urllib.parse.urlparse(url)
        raw_id = urllib.parse.parse_qs(parsed.query).get("id", [""])[0]
        return int(raw_id) if raw_id.isdigit() else 0
    except (ValueError, TypeError):
        return 0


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
                name = _unescape_text(raw.get("itemname"))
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
        cmid_to_uid: Dict[int, str] = {}
        mod_cmid_to_uid: Dict[Tuple[str, int], str] = {}
        cmid_meta: Dict[int, Dict[str, Any]] = {}

        def _register_cmid(
            modname: str,
            cmid: int,
            uid: str,
            meta: Optional[Dict[str, Any]] = None,
        ) -> None:
            if cmid <= 0 or not uid:
                return
            cmid_to_uid.setdefault(cmid, uid)
            if modname:
                mod_cmid_to_uid.setdefault((modname, cmid), uid)
            if meta:
                existing_meta = cmid_meta.get(cmid)
                if existing_meta is None:
                    cmid_meta[cmid] = dict(meta)
                else:
                    for key, val in meta.items():
                        if val and not existing_meta.get(key):
                            existing_meta[key] = val

        # 1. Assignments
        for course_entry in assign_payload.get("courses", []):
            cid = int(course_entry.get("id") or 0)
            cname = _unescape_text(
                course_entry.get("fullname") or course_lookup.get(cid), f"Curso {cid}"
            )
            for a in course_entry.get("assignments", []):
                aid = int(a.get("id") or 0)
                cmid = int(a.get("cmid") or 0)
                uid = f"assign:{aid}"
                title = _unescape_text(a.get("name"), "Tarea sin título")
                due_at = int(a.get("duedate") or 0) or None
                cutoff_at = int(a.get("cutoffdate") or 0) or None
                allow_from = int(a.get("allowsubmissionsfromdate") or 0) or None
                sub_status = sub_map.get(aid) or comp_map.get(cmid, "pending")
                url = (
                    f"https://www.uneti.edu.ve/campus/mod/assign/view.php?id={cmid}"
                    if cmid
                    else ""
                )
                desc = _strip_html(str(a.get("intro") or ""))
                lastmod = int(a.get("timemodified") or 0)
                _register_cmid(
                    "assign",
                    cmid,
                    uid,
                    {
                        "course_id": cid,
                        "course_name": cname,
                        "title": title,
                        "url": url,
                        "description": desc,
                        "allow_from_at": allow_from,
                        "last_modified": lastmod,
                    },
                )
                events_by_uid[uid] = UpcomingEvent(
                    event_uid=uid,
                    course_id=cid,
                    course_name=cname,
                    title=title,
                    event_type="assign",
                    due_at=due_at,
                    cutoff_at=cutoff_at,
                    allow_from_at=allow_from,
                    status=classify_event_bucket(due_at, sub_status, now=ref_now),
                    submission_status=sub_status,
                    url=url,
                    description=desc,
                    last_modified=lastmod,
                )

        # 2. Quizzes
        for q in quiz_payload.get("quizzes", []):
            qid = int(q.get("id") or 0)
            cid = int(q.get("course") or 0)
            cname = _unescape_text(course_lookup.get(cid), f"Curso {cid}")
            uid = f"quiz:{qid}"
            title = _unescape_text(q.get("name"), "Cuestionario")
            due_at = int(q.get("timeclose") or 0) or None
            open_at = int(q.get("timeopen") or 0) or None
            cmid = int(q.get("coursemodule") or 0)
            sub_status = comp_map.get(cmid, "pending")
            url = (
                f"https://www.uneti.edu.ve/campus/mod/quiz/view.php?id={cmid}"
                if cmid
                else ""
            )
            desc = _strip_html(str(q.get("intro") or ""))
            lastmod = int(q.get("timemodified") or 0)
            _register_cmid(
                "quiz",
                cmid,
                uid,
                {
                    "course_id": cid,
                    "course_name": cname,
                    "title": title,
                    "url": url,
                    "description": desc,
                    "allow_from_at": open_at,
                    "last_modified": lastmod,
                },
            )
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=title,
                event_type="quiz",
                due_at=due_at,
                allow_from_at=open_at,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=url,
                description=desc,
                last_modified=lastmod,
            )

        # 3. Glossaries (mod_glossary_get_glossaries_by_courses)
        for g in (glossary_payload or {}).get("glossaries", []):
            gid = int(g.get("id") or 0)
            cid = int(g.get("course") or 0)
            cmid = int(g.get("coursemodule") or 0)
            uid = f"glossary:{gid}"
            cname = _unescape_text(course_lookup.get(cid), f"Curso {cid}")
            title = _unescape_text(g.get("name"), "Glosario")
            url = f"https://www.uneti.edu.ve/campus/mod/glossary/view.php?id={cmid}" if cmid else ""
            desc = _strip_html(str(g.get("intro") or ""))
            allow_from = int(g.get("assesstimestart") or 0) or None
            lastmod = int(g.get("timemodified") or 0)
            _register_cmid(
                "glossary",
                cmid,
                uid,
                {
                    "course_id": cid,
                    "course_name": cname,
                    "title": title,
                    "url": url,
                    "description": desc,
                    "allow_from_at": allow_from,
                    "last_modified": lastmod,
                },
            )
            due_at = int(g.get("assesstimefinish") or 0) or None
            if not due_at:
                continue
            sub_status = comp_map.get(cmid, "pending")
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=title,
                event_type="glossary",
                due_at=due_at,
                allow_from_at=allow_from,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=url,
                description=desc,
                last_modified=lastmod,
            )

        # 4. Forums (mod_forum_get_forums_by_courses)
        for f in (forum_payload or []):
            fid = int(f.get("id") or 0)
            cid = int(f.get("course") or 0)
            cmid = int(f.get("cmid") or 0)
            uid = f"forum:{fid}"
            cname = _unescape_text(course_lookup.get(cid), f"Curso {cid}")
            title = _unescape_text(f.get("name"), "Foro")
            url = f"https://www.uneti.edu.ve/campus/mod/forum/view.php?id={cmid}" if cmid else ""
            desc = _strip_html(str(f.get("intro") or ""))
            lastmod = int(f.get("timemodified") or 0)
            _register_cmid(
                "forum",
                cmid,
                uid,
                {
                    "course_id": cid,
                    "course_name": cname,
                    "title": title,
                    "url": url,
                    "description": desc,
                    "last_modified": lastmod,
                },
            )
            due_at = int(f.get("duedate") or 0) or None
            cutoff_at = int(f.get("cutoffdate") or 0) or None
            if not due_at:
                due_at = cutoff_at or (int(f.get("assesstimefinish") or 0) or None)
            if not due_at:
                continue
            sub_status = comp_map.get(cmid, "pending")
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=title,
                event_type="forum",
                due_at=due_at,
                cutoff_at=cutoff_at,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=url,
                description=desc,
                last_modified=lastmod,
            )

        # 5. Workshops (mod_workshop_get_workshops_by_courses)
        for w in (workshop_payload or {}).get("workshops", []):
            wid = int(w.get("id") or 0)
            cid = int(w.get("course") or 0)
            cmid = int(w.get("coursemodule") or 0)
            uid = f"workshop:{wid}"
            cname = _unescape_text(course_lookup.get(cid), f"Curso {cid}")
            title = _unescape_text(w.get("name"), "Taller")
            url = f"https://www.uneti.edu.ve/campus/mod/workshop/view.php?id={cmid}" if cmid else ""
            desc = _strip_html(str(w.get("intro") or ""))
            allow_from = int(w.get("submissionstart") or 0) or None
            lastmod = int(w.get("timemodified") or 0)
            _register_cmid(
                "workshop",
                cmid,
                uid,
                {
                    "course_id": cid,
                    "course_name": cname,
                    "title": title,
                    "url": url,
                    "description": desc,
                    "allow_from_at": allow_from,
                    "last_modified": lastmod,
                },
            )
            due_at = int(w.get("submissionend") or 0) or int(w.get("assessmentend") or 0) or None
            if not due_at:
                continue
            sub_status = comp_map.get(cmid, "pending")
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=title,
                event_type="workshop",
                due_at=due_at,
                cutoff_at=int(w.get("assessmentend") or 0) or None,
                allow_from_at=allow_from,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=url,
                description=desc,
                last_modified=lastmod,
            )

        # 6. Lessons (mod_lesson_get_lessons_by_courses)
        for l in (lesson_payload or {}).get("lessons", []):
            lid = int(l.get("id") or 0)
            cid = int(l.get("course") or 0)
            cmid = int(l.get("coursemodule") or 0)
            uid = f"lesson:{lid}"
            cname = _unescape_text(course_lookup.get(cid), f"Curso {cid}")
            title = _unescape_text(l.get("name"), "Lección")
            url = f"https://www.uneti.edu.ve/campus/mod/lesson/view.php?id={cmid}" if cmid else ""
            desc = _strip_html(str(l.get("intro") or ""))
            allow_from = int(l.get("available") or 0) or None
            lastmod = int(l.get("timemodified") or 0)
            _register_cmid(
                "lesson",
                cmid,
                uid,
                {
                    "course_id": cid,
                    "course_name": cname,
                    "title": title,
                    "url": url,
                    "description": desc,
                    "allow_from_at": allow_from,
                    "last_modified": lastmod,
                },
            )
            due_at = int(l.get("deadline") or 0) or None
            if not due_at:
                continue
            sub_status = comp_map.get(cmid, "pending")
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=title,
                event_type="lesson",
                due_at=due_at,
                allow_from_at=allow_from,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=url,
                description=desc,
                last_modified=lastmod,
            )

        # 7. Course Contents fallback & completion enrichment (captures Moodle 4.x/5.x dates & cmid mappings)
        for cid, sections in (course_contents_map or {}).items():
            cname = _unescape_text(course_lookup.get(cid), f"Curso {cid}")
            for sec in sections:
                for mod in sec.get("modules", []):
                    modname = str(mod.get("modname") or "").lower()
                    instance_id = int(mod.get("instance") or 0)
                    cmid = int(mod.get("id") or 0)
                    if not modname or instance_id <= 0:
                        continue
                    uid = f"{modname}:{instance_id}"
                    mod_title = _unescape_text(mod.get("name"), "Actividad")
                    mod_url = str(mod.get("url") or "")
                    mod_desc = _strip_html(str(mod.get("description") or ""))
                    _register_cmid(
                        modname,
                        cmid,
                        uid,
                        {
                            "course_id": cid,
                            "course_name": cname,
                            "title": mod_title,
                            "url": mod_url,
                            "description": mod_desc,
                        },
                    )
                    due_at = _extract_module_due_from_contents(mod)
                    comp_state = comp_map.get(cmid)

                    if uid in events_by_uid:
                        existing = events_by_uid[uid]
                        if not existing.due_at and due_at:
                            existing.due_at = due_at
                        if not existing.url and mod_url:
                            existing.url = mod_url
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
                        title=mod_title,
                        event_type=ev_type,
                        due_at=due_at,
                        status=classify_event_bucket(due_at, sub_status, now=ref_now),
                        submission_status=sub_status,
                        url=mod_url,
                        description=mod_desc,
                        last_modified=0,
                    )

        # 8. Calendar Action Events + Upcoming Calendar View (resolving cmid -> canonical UID & nested course metadata)
        combined_cal_events: List[Dict[str, Any]] = []
        combined_cal_events.extend(calendar_payload.get("events", []))
        combined_cal_events.extend((upcoming_calendar_payload or {}).get("events", []))

        for ev in combined_cal_events:
            comp = str(ev.get("component") or "calendar")
            modname = str(ev.get("modulename") or "").lower()
            if not modname and comp.startswith("mod_"):
                modname = comp[4:].lower()
            raw_instance = int(ev.get("instance") or 0)
            ev_url = str(ev.get("url") or "")
            url_cmid = _extract_cmid_from_url(ev_url)

            ev_course_obj = ev.get("course") if isinstance(ev.get("course"), dict) else {}
            raw_cid = int(ev.get("courseid") or 0)
            obj_cid = int(ev_course_obj.get("id") or 0)
            cid = raw_cid if raw_cid > 1 else (obj_cid or raw_cid)
            ev_cname = _unescape_text(
                ev_course_obj.get("fullname") or ev_course_obj.get("fullnamedisplay")
            )

            resolved_cmid = 0
            candidate_uid = ""
            if modname and raw_instance and (modname, raw_instance) in mod_cmid_to_uid:
                resolved_cmid = raw_instance
                candidate_uid = mod_cmid_to_uid[(modname, raw_instance)]
            elif modname and url_cmid and (modname, url_cmid) in mod_cmid_to_uid:
                resolved_cmid = url_cmid
                candidate_uid = mod_cmid_to_uid[(modname, url_cmid)]
            elif raw_instance and raw_instance in cmid_to_uid:
                resolved_cmid = raw_instance
                candidate_uid = cmid_to_uid[raw_instance]
            elif url_cmid and url_cmid in cmid_to_uid:
                resolved_cmid = url_cmid
                candidate_uid = cmid_to_uid[url_cmid]
            elif modname and raw_instance:
                resolved_cmid = url_cmid or raw_instance
                candidate_uid = f"{modname}:{raw_instance}"
            else:
                resolved_cmid = url_cmid

            ev_eventtype = str(ev.get("eventtype") or "").lower()
            cal_ts = int(ev.get("timestart") or ev.get("timesort") or 0) or None

            if candidate_uid and candidate_uid in events_by_uid:
                existing = events_by_uid[candidate_uid]
                if not existing.url and ev_url:
                    existing.url = ev_url
                if existing.course_id <= 1 and cid > 1:
                    existing.course_id = cid
                    existing.course_name = (
                        _unescape_text(course_lookup.get(cid))
                        or ev_cname
                        or existing.course_name
                    )
                if cal_ts:
                    if ev_eventtype == "open":
                        if not existing.allow_from_at:
                            existing.allow_from_at = cal_ts
                    elif not existing.due_at:
                        existing.due_at = cal_ts
                        existing.status = classify_event_bucket(
                            existing.due_at, existing.submission_status, now=ref_now
                        )
                continue

            uid = candidate_uid or f"{comp}:{ev.get('id') or raw_instance}"
            if uid in events_by_uid:
                continue

            meta = cmid_meta.get(resolved_cmid, {}) if resolved_cmid > 0 else {}
            if cid <= 1 and int(meta.get("course_id") or 0) > 1:
                cid = int(meta["course_id"])

            if cid in course_lookup:
                cname = _unescape_text(course_lookup[cid])
            elif ev_cname and cid > 1:
                cname = ev_cname
            elif meta.get("course_name"):
                cname = str(meta["course_name"])
            elif cid <= 1:
                cname = "General UNETI"
            else:
                cname = f"Curso {cid}"

            due_at = None if ev_eventtype == "open" else cal_ts
            allow_from_at = cal_ts if ev_eventtype == "open" else meta.get("allow_from_at")
            sub_status = comp_map.get(resolved_cmid, "pending") if resolved_cmid > 0 else "pending"
            title = (
                meta.get("title")
                or _unescape_text(ev.get("activityname"))
                or _unescape_text(ev.get("name"), "Evento del curso")
            )
            ev_type = (
                modname
                if modname in ("assign", "quiz", "glossary", "forum", "workshop", "lesson")
                else "calendar"
            )
            events_by_uid[uid] = UpcomingEvent(
                event_uid=uid,
                course_id=cid,
                course_name=cname,
                title=title,
                event_type=ev_type,
                due_at=due_at,
                allow_from_at=allow_from_at,
                status=classify_event_bucket(due_at, sub_status, now=ref_now),
                submission_status=sub_status,
                url=ev_url or str(meta.get("url") or ""),
                description=str(meta.get("description") or "") or _strip_html(str(ev.get("description") or "")),
                last_modified=int(ev.get("timemodified") or meta.get("last_modified") or 0),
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
        cancel_event: Optional[threading.Event] = None,
    ) -> SyncResult:
        """Execute a full sync cycle against the active MoodleTransport."""
        def report(msg: str) -> None:
            if progress_cb:
                progress_cb(msg)

        def check_cancel() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise SyncCancelledError("Verificación detenida por el usuario.")

        self.transport.set_cancel_event(cancel_event)
        try:
            check_cancel()
            if leader_check is not None and not leader_check():
                return SyncResult(
                    success=False,
                    error_message="Instancia en espera: otra instancia más reciente tiene el liderazgo activo.",
                )

            report("Verificando conectividad con UNETI...")
            if not self.transport.check_connectivity():
                check_cancel()
                return SyncResult(
                    success=False,
                    error_message="No hay conexión a internet o el sitio de UNETI no está disponible.",
                    raw_dumps=self._flush_dumps(),
                )

            check_cancel()
            report("Validando sesión de usuario...")
            site_info = self.transport.get_site_info(token)
            userid = site_info.get("userid")
            if not userid:
                check_cancel()
                return SyncResult(
                    success=False,
                    error_message="No se pudo obtener el identificador de usuario.",
                    token_expired=True,
                    raw_dumps=self._flush_dumps(),
                )

            check_cancel()
            report("Obteniendo cursos inscritos...")
            raw_courses = self.transport.get_enrolled_courses(token, int(userid))
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            courses = [
                Course(
                    course_id=int(c["id"]),
                    fullname=_unescape_text(c.get("fullname"), f"Curso {c['id']}"),
                    shortname=_unescape_text(c.get("shortname")),
                    last_synced=now_str,
                )
                for c in raw_courses
                if "id" in c
            ]
            course_lookup = {c.course_id: c.fullname for c in courses}
            course_ids = [c.course_id for c in courses]

            check_cancel()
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
                check_cancel()
                try:
                    return fn()
                except (MoodleAuthError, MoodleNetworkError, SyncCancelledError):
                    raise
                except MoodleError as exc:
                    logger.debug(f"{label} skipped: {exc}")
                    return default

            with ThreadPoolExecutor(max_workers=5) as executor:
                all_futures: List[Any] = []

                def _submit(fn, *fargs, **fkwargs):
                    fut = executor.submit(fn, *fargs, **fkwargs)
                    all_futures.append(fut)
                    return fut

                try:
                    course_futures = []
                    for course in courses:
                        check_cancel()
                        cid = course.course_id
                        course_futures.append(
                            (
                                course,
                                _submit(self.transport.get_course_grades, token, cid, uid_int),
                                _submit(
                                    _safe_optional,
                                    lambda c=cid: self.transport.get_course_blocks(token, c),
                                    f"core_block_get_course_blocks({cid})",
                                    None,
                                ),
                                _submit(
                                    _safe_optional,
                                    lambda c=cid: self.transport.get_course_contents(token, c),
                                    f"core_course_get_contents({cid})",
                                    None,
                                ),
                                _submit(
                                    _safe_optional,
                                    lambda c=cid: self.transport.get_activities_completion_status(token, c, uid_int),
                                    f"core_completion_get_activities_completion_status({cid})",
                                    None,
                                ),
                            )
                        )

                    assign_fut = (
                        _submit(
                            _safe_optional,
                            lambda: self.transport.get_assignments(token, course_ids),
                            "mod_assign_get_assignments",
                            {},
                        )
                        if course_ids
                        else None
                    )
                    quiz_fut = (
                        _submit(
                            _safe_optional,
                            lambda: self.transport.get_quizzes(token, course_ids),
                            "mod_quiz_get_quizzes_by_courses",
                            {},
                        )
                        if course_ids
                        else None
                    )
                    glossary_fut = (
                        _submit(
                            _safe_optional,
                            lambda: self.transport.get_glossaries(token, course_ids),
                            "mod_glossary_get_glossaries_by_courses",
                            {},
                        )
                        if course_ids
                        else None
                    )
                    forum_fut = (
                        _submit(
                            _safe_optional,
                            lambda: self.transport.get_forums(token, course_ids),
                            "mod_forum_get_forums_by_courses",
                            [],
                        )
                        if course_ids
                        else None
                    )
                    workshop_fut = (
                        _submit(
                            _safe_optional,
                            lambda: self.transport.get_workshops(token, course_ids),
                            "mod_workshop_get_workshops_by_courses",
                            {},
                        )
                        if course_ids
                        else None
                    )
                    lesson_fut = (
                        _submit(
                            _safe_optional,
                            lambda: self.transport.get_lessons(token, course_ids),
                            "mod_lesson_get_lessons_by_courses",
                            {},
                        )
                        if course_ids
                        else None
                    )
                    cal_fut = _submit(
                        _safe_optional,
                        lambda: self.transport.get_calendar_events(
                            token, timesort_from=max(0, ref_now - 14 * 86400), limitnum=50
                        ),
                        "core_calendar_get_action_events_by_timesort",
                        {},
                    )
                    upcoming_fut = _submit(
                        _safe_optional,
                        lambda: self.transport.get_calendar_upcoming_view(token),
                        "core_calendar_get_calendar_upcoming_view",
                        {},
                    )

                    # Wait for assignment list first so submission checks can run in parallel with remaining tasks
                    sub_futures: List[tuple[int, Any]] = []
                    if assign_fut is not None:
                        check_cancel()
                        assign_payload = assign_fut.result() or {}
                        for course_entry in assign_payload.get("courses", []):
                            for a in course_entry.get("assignments", []):
                                check_cancel()
                                aid = int(a.get("id") or 0)
                                if aid <= 0:
                                    continue
                                sub_futures.append(
                                    (
                                        aid,
                                        _submit(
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
                        check_cancel()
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
                        check_cancel()
                        sub_payload = sfut.result()
                        if sub_payload is not None:
                            submission_map[aid] = self._extract_submission_status(sub_payload)

                    check_cancel()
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
                except BaseException:
                    for fut in all_futures:
                        fut.cancel()
                    raise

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

            check_cancel()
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

            check_cancel()
            if leader_check is not None and not leader_check():
                self.transport.clear_captured_dumps()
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

        except SyncCancelledError:
            self.transport.clear_captured_dumps()
            logger.info("Verificación detenida por el usuario (sin cambios guardados en la base de datos).")
            return SyncResult(
                success=False,
                cancelled=True,
                error_message="Verificación detenida por el usuario.",
            )
        except MoodleAuthError as exc:
            if cancel_event is not None and cancel_event.is_set():
                self.transport.clear_captured_dumps()
                logger.info("Verificación detenida por el usuario (sin cambios guardados en la base de datos).")
                return SyncResult(
                    success=False,
                    cancelled=True,
                    error_message="Verificación detenida por el usuario.",
                )
            return SyncResult(
                success=False,
                error_message=str(exc),
                token_expired=True,
                raw_dumps=self._flush_dumps(),
            )
        except MoodleNetworkError as exc:
            if cancel_event is not None and cancel_event.is_set():
                self.transport.clear_captured_dumps()
                logger.info("Verificación detenida por el usuario (sin cambios guardados en la base de datos).")
                return SyncResult(
                    success=False,
                    cancelled=True,
                    error_message="Verificación detenida por el usuario.",
                )
            return SyncResult(
                success=False,
                error_message=str(exc),
                raw_dumps=self._flush_dumps(),
            )
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                self.transport.clear_captured_dumps()
                logger.info("Verificación detenida por el usuario (sin cambios guardados en la base de datos).")
                return SyncResult(
                    success=False,
                    cancelled=True,
                    error_message="Verificación detenida por el usuario.",
                )
            logger.exception("Unexpected error during sync")
            return SyncResult(
                success=False,
                error_message=f"Error inesperado durante la sincronización: {exc}",
                raw_dumps=self._flush_dumps(),
            )
        finally:
            self.transport.set_cancel_event(None)

    def _flush_dumps(self) -> List[Any]:
        dumps = self.transport.pop_captured_dumps()
        if dumps:
            self.repository.add_raw_dumps(dumps)
        return dumps
