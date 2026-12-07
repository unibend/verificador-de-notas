"""Pure diff engine comparing previous and current grades, courses, and upcoming events."""

from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Tuple

from .models import (
    ChangeEvent,
    Course,
    GradeItem,
    UpcomingEvent,
    format_unix_timestamp,
)


def diff_snapshots(
    current_courses: List[Course],
    previous_courses: List[Course],
    current_grades: List[GradeItem],
    previous_grades: List[GradeItem],
    current_events: List[UpcomingEvent],
    previous_events: List[UpcomingEvent],
    is_initial: bool,
) -> List[ChangeEvent]:
    """Compare previous vs current courses, grades, and upcoming events."""
    if is_initial:
        return []

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    changes: List[ChangeEvent] = []

    # 1. Course additions / removals
    prev_course_map: Dict[int, Course] = {c.course_id: c for c in previous_courses}
    curr_course_map: Dict[int, Course] = {c.course_id: c for c in current_courses}

    added_course_ids = set(curr_course_map.keys()) - set(prev_course_map.keys())
    removed_course_ids = set(prev_course_map.keys()) - set(curr_course_map.keys())

    for cid in sorted(added_course_ids):
        changes.append(
            ChangeEvent(
                category="course_added",
                course_name=curr_course_map[cid].fullname,
                title=curr_course_map[cid].fullname,
                new_value="Inscrito",
                detected_at=now_str,
            )
        )

    for cid in sorted(removed_course_ids):
        changes.append(
            ChangeEvent(
                category="course_removed",
                course_name=prev_course_map[cid].fullname,
                title=prev_course_map[cid].fullname,
                previous_value="Inscrito",
                detected_at=now_str,
            )
        )

    for cid in sorted(set(curr_course_map.keys()) & set(prev_course_map.keys())):
        prev_c = prev_course_map[cid]
        curr_c = curr_course_map[cid]
        prev_url = (prev_c.channel_url or "").strip()
        curr_url = (curr_c.channel_url or "").strip()
        if prev_url == curr_url:
            continue
        link_title = curr_c.channel_title or prev_c.channel_title or "Enlace de grupo"
        if not prev_url and curr_url:
            changes.append(
                ChangeEvent(
                    category="course_link_added",
                    course_name=curr_c.fullname,
                    title=link_title,
                    new_value=curr_url,
                    detected_at=now_str,
                )
            )
        elif prev_url and not curr_url:
            changes.append(
                ChangeEvent(
                    category="course_link_removed",
                    course_name=curr_c.fullname,
                    title=link_title,
                    previous_value=prev_url,
                    detected_at=now_str,
                )
            )
        else:
            changes.append(
                ChangeEvent(
                    category="course_link_updated",
                    course_name=curr_c.fullname,
                    title=link_title,
                    previous_value=prev_url,
                    new_value=curr_url,
                    detected_at=now_str,
                )
            )

    # 2. Grade diffs keyed by (course_id, item_id, assignment_name)
    def grade_key(g: GradeItem) -> Tuple[int, int, str]:
        return (int(g.course_id or 0), int(g.item_id or 0), g.assignment_name)

    prev_grades_map = {grade_key(g): g for g in previous_grades}
    for curr in current_grades:
        key = grade_key(curr)
        prev = prev_grades_map.get(key)
        if prev is None:
            if curr.grade is not None and (curr.course_id not in added_course_ids):
                changes.append(
                    ChangeEvent(
                        category="grade_new",
                        course_name=curr.course_name,
                        title=curr.assignment_name,
                        new_value=str(curr.grade),
                        detected_at=now_str,
                    )
                )
            continue

        if curr.grade != prev.grade:
            if prev.grade is None and curr.grade is not None:
                changes.append(
                    ChangeEvent(
                        category="grade_new",
                        course_name=curr.course_name,
                        title=curr.assignment_name,
                        new_value=str(curr.grade),
                        detected_at=now_str,
                    )
                )
            elif prev.grade is not None:
                changes.append(
                    ChangeEvent(
                        category="grade_updated",
                        course_name=curr.course_name,
                        title=curr.assignment_name,
                        previous_value=str(prev.grade),
                        new_value=str(curr.grade if curr.grade is not None else "Sin calificar"),
                        detected_at=now_str,
                    )
                )

    # 3. Upcoming events & deadlines diffs keyed by event_uid
    prev_events_map = {e.event_uid: e for e in previous_events}
    curr_events_map = {e.event_uid: e for e in current_events}

    for uid, curr_ev in curr_events_map.items():
        prev_ev = prev_events_map.get(uid)
        if prev_ev is None:
            changes.append(
                ChangeEvent(
                    category="event_new",
                    course_name=curr_ev.course_name,
                    title=curr_ev.title,
                    new_value=format_unix_timestamp(curr_ev.due_at),
                    detected_at=now_str,
                )
            )
            continue

        if curr_ev.due_at != prev_ev.due_at:
            changes.append(
                ChangeEvent(
                    category="event_deadline_changed",
                    course_name=curr_ev.course_name,
                    title=curr_ev.title,
                    previous_value=format_unix_timestamp(prev_ev.due_at),
                    new_value=format_unix_timestamp(curr_ev.due_at),
                    detected_at=now_str,
                )
            )
        elif curr_ev.cutoff_at != prev_ev.cutoff_at:
            changes.append(
                ChangeEvent(
                    category="event_deadline_changed",
                    course_name=curr_ev.course_name,
                    title=f"{curr_ev.title} (Cierre)",
                    previous_value=format_unix_timestamp(prev_ev.cutoff_at),
                    new_value=format_unix_timestamp(curr_ev.cutoff_at),
                    detected_at=now_str,
                )
            )

        if curr_ev.submission_status != prev_ev.submission_status:
            changes.append(
                ChangeEvent(
                    category="event_status_changed",
                    course_name=curr_ev.course_name,
                    title=curr_ev.title,
                    previous_value=prev_ev.submission_status,
                    new_value=curr_ev.submission_status,
                    detected_at=now_str,
                )
            )
        elif curr_ev.title != prev_ev.title or curr_ev.last_modified > prev_ev.last_modified:
            changes.append(
                ChangeEvent(
                    category="event_updated",
                    course_name=curr_ev.course_name,
                    title=curr_ev.title,
                    previous_value=prev_ev.title,
                    new_value="Contenido actualizado",
                    detected_at=now_str,
                )
            )

    for uid, prev_ev in prev_events_map.items():
        if uid not in curr_events_map and (prev_ev.course_id not in removed_course_ids):
            changes.append(
                ChangeEvent(
                    category="event_removed",
                    course_name=prev_ev.course_name,
                    title=prev_ev.title,
                    previous_value=format_unix_timestamp(prev_ev.due_at),
                    detected_at=now_str,
                )
            )

    return changes
