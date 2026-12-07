"""Unified SQLite persistence layer for Verificador de Notas UNETI v4."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import (
    AppPreferences,
    ChangeEvent,
    Course,
    GradeItem,
    RawApiDump,
    UpcomingEvent,
)
from .paths import get_db_path


class StorageRepository:
    """Thread-safe SQLite repository storing all application state."""

    def __init__(self, db_path: Optional[str | Path] = None):
        self.db_path = str(db_path if db_path is not None else get_db_path())
        self._lock = threading.RLock()
        self._memory_conn: Optional[sqlite3.Connection] = None
        if self.db_path == ":memory:":
            self._memory_conn = sqlite3.connect(":memory:", timeout=15.0, check_same_thread=False)
            self._memory_conn.row_factory = sqlite3.Row
        else:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        if self._memory_conn is not None:
            return self._memory_conn
        conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def _close_if_file(self, conn: sqlite3.Connection) -> None:
        if self._memory_conn is None:
            conn.close()

    def _init_schema(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                if self._memory_conn is None:
                    cur.execute("PRAGMA journal_mode=WAL;")
                    cur.execute("PRAGMA synchronous=NORMAL;")
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS preferences (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS instance_leader (
                        slot INTEGER PRIMARY KEY CHECK (slot = 1),
                        instance_id TEXT NOT NULL,
                        pid INTEGER NOT NULL,
                        last_used_at REAL NOT NULL,
                        heartbeat_at REAL NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS courses (
                        moodle_id INTEGER PRIMARY KEY,
                        fullname TEXT NOT NULL,
                        shortname TEXT NOT NULL DEFAULT '',
                        last_synced TEXT NOT NULL DEFAULT '',
                        channel_url TEXT NOT NULL DEFAULT '',
                        channel_title TEXT NOT NULL DEFAULT '',
                        channel_platform TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                existing_cols = {
                    row["name"] for row in cur.execute("PRAGMA table_info(courses)").fetchall()
                }
                for col_name in ("channel_url", "channel_title", "channel_platform"):
                    if col_name not in existing_cols:
                        cur.execute(
                            f"ALTER TABLE courses ADD COLUMN {col_name} TEXT NOT NULL DEFAULT ''"
                        )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS grade_items (
                        course_id INTEGER NOT NULL,
                        item_id INTEGER NOT NULL,
                        course_name TEXT NOT NULL,
                        assignment_name TEXT NOT NULL,
                        grade REAL,
                        max_grade REAL,
                        percentage TEXT NOT NULL DEFAULT '',
                        grade_date TEXT NOT NULL DEFAULT '',
                        last_updated TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY (course_id, item_id)
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS upcoming_events (
                        event_uid TEXT PRIMARY KEY,
                        course_id INTEGER NOT NULL,
                        course_name TEXT NOT NULL,
                        title TEXT NOT NULL,
                        event_type TEXT NOT NULL DEFAULT 'assign',
                        due_at INTEGER,
                        cutoff_at INTEGER,
                        allow_from_at INTEGER,
                        status TEXT NOT NULL DEFAULT 'upcoming',
                        submission_status TEXT NOT NULL DEFAULT 'pending',
                        url TEXT NOT NULL DEFAULT '',
                        description TEXT NOT NULL DEFAULT '',
                        last_modified INTEGER NOT NULL DEFAULT 0
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS change_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        detected_at TEXT NOT NULL,
                        category TEXT NOT NULL,
                        course_name TEXT NOT NULL,
                        title TEXT NOT NULL,
                        previous_value TEXT NOT NULL DEFAULT '',
                        new_value TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS raw_dumps (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        captured_at TEXT NOT NULL,
                        wsfunction TEXT NOT NULL,
                        transport_mode TEXT NOT NULL,
                        status TEXT NOT NULL,
                        latency_ms REAL NOT NULL DEFAULT 0,
                        payload_json TEXT NOT NULL,
                        is_error INTEGER NOT NULL DEFAULT 0
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp TEXT NOT NULL,
                        level TEXT NOT NULL,
                        logger_name TEXT NOT NULL,
                        module TEXT NOT NULL,
                        func_name TEXT NOT NULL,
                        line_no INTEGER NOT NULL,
                        message TEXT NOT NULL,
                        exception TEXT
                    )
                    """
                )
                conn.commit()
            finally:
                self._close_if_file(conn)

    # --- Preferences ---

    def load_preferences(self) -> AppPreferences:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT key, value FROM preferences").fetchall()
                data: Dict[str, Any] = {}
                for row in rows:
                    try:
                        data[row["key"]] = json.loads(row["value"])
                    except json.JSONDecodeError:
                        data[row["key"]] = row["value"]
                return AppPreferences.from_dict(data)
            finally:
                self._close_if_file(conn)

    def save_preferences(self, prefs: AppPreferences) -> None:
        with self._lock:
            conn = self._connect()
            try:
                for key, value in prefs.to_dict().items():
                    conn.execute(
                        "INSERT OR REPLACE INTO preferences (key, value) VALUES (?, ?)",
                        (key, json.dumps(value)),
                    )
                conn.commit()
            finally:
                self._close_if_file(conn)

    def load_ui_layout(self) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT value FROM preferences WHERE key = ?",
                    ("ui_layout",),
                ).fetchone()
                if row is None:
                    return {}
                try:
                    parsed = json.loads(row["value"])
                    return parsed if isinstance(parsed, dict) else {}
                except json.JSONDecodeError:
                    return {}
            finally:
                self._close_if_file(conn)

    def save_ui_layout(self, layout: Dict[str, Any]) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO preferences (key, value) VALUES (?, ?)",
                    ("ui_layout", json.dumps(layout)),
                )
                conn.commit()
            finally:
                self._close_if_file(conn)

    # --- Courses & Grades ---

    def replace_courses_and_grades(self, courses: List[Course], grades: List[GradeItem]) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM courses")
                conn.execute("DELETE FROM grade_items")
                conn.executemany(
                    """
                    INSERT INTO courses
                    (moodle_id, fullname, shortname, last_synced, channel_url, channel_title, channel_platform)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            c.course_id,
                            c.fullname,
                            c.shortname,
                            c.last_synced or now,
                            c.channel_url,
                            c.channel_title,
                            c.channel_platform,
                        )
                        for c in courses
                    ],
                )
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO grade_items
                    (course_id, item_id, course_name, assignment_name, grade, max_grade, percentage, grade_date, last_updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            int(g.course_id or 0),
                            int(g.item_id or idx + 1),
                            g.course_name,
                            g.assignment_name,
                            g.grade,
                            g.max_grade,
                            g.percentage,
                            g.grade_date,
                            now,
                        )
                        for idx, g in enumerate(grades)
                    ],
                )
                conn.commit()
            finally:
                self._close_if_file(conn)

    def load_courses(self) -> List[Course]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM courses ORDER BY fullname").fetchall()
                return [
                    Course(
                        course_id=row["moodle_id"],
                        fullname=row["fullname"],
                        shortname=row["shortname"],
                        last_synced=row["last_synced"],
                        channel_url=row["channel_url"],
                        channel_title=row["channel_title"],
                        channel_platform=row["channel_platform"],
                    )
                    for row in rows
                ]
            finally:
                self._close_if_file(conn)

    def load_grades(self) -> List[GradeItem]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM grade_items ORDER BY course_name, assignment_name"
                ).fetchall()
                return [
                    GradeItem(
                        course_name=row["course_name"],
                        assignment_name=row["assignment_name"],
                        grade=row["grade"],
                        max_grade=row["max_grade"],
                        percentage=row["percentage"],
                        grade_date=row["grade_date"],
                        course_id=row["course_id"],
                        item_id=row["item_id"],
                    )
                    for row in rows
                ]
            finally:
                self._close_if_file(conn)

    # --- Upcoming Events & Deadlines ---

    def replace_events(self, events: List[UpcomingEvent]) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM upcoming_events")
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO upcoming_events
                    (event_uid, course_id, course_name, title, event_type, due_at, cutoff_at,
                     allow_from_at, status, submission_status, url, description, last_modified)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            e.event_uid,
                            e.course_id,
                            e.course_name,
                            e.title,
                            e.event_type,
                            e.due_at,
                            e.cutoff_at,
                            e.allow_from_at,
                            e.status,
                            e.submission_status,
                            e.url,
                            e.description,
                            e.last_modified,
                        )
                        for e in events
                    ],
                )
                conn.commit()
            finally:
                self._close_if_file(conn)

    def load_events(self) -> List[UpcomingEvent]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM upcoming_events
                    ORDER BY CASE WHEN due_at IS NULL OR due_at <= 0 THEN 1 ELSE 0 END, due_at ASC, title ASC
                    """
                ).fetchall()
                return [
                    UpcomingEvent(
                        event_uid=row["event_uid"],
                        course_id=row["course_id"],
                        course_name=row["course_name"],
                        title=row["title"],
                        event_type=row["event_type"],
                        due_at=row["due_at"],
                        cutoff_at=row["cutoff_at"],
                        allow_from_at=row["allow_from_at"],
                        status=row["status"],
                        submission_status=row["submission_status"],
                        url=row["url"],
                        description=row["description"],
                        last_modified=row["last_modified"],
                    )
                    for row in rows
                ]
            finally:
                self._close_if_file(conn)

    def has_snapshot(self) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                c_count = conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
                g_count = conn.execute("SELECT COUNT(*) FROM grade_items").fetchone()[0]
                e_count = conn.execute("SELECT COUNT(*) FROM upcoming_events").fetchone()[0]
                return (c_count + g_count + e_count) > 0
            finally:
                self._close_if_file(conn)

    def clear_academic_data(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM courses")
                conn.execute("DELETE FROM grade_items")
                conn.execute("DELETE FROM upcoming_events")
                conn.commit()
            finally:
                self._close_if_file(conn)

    # --- Change History ---

    def add_changes(self, changes: List[ChangeEvent]) -> None:
        if not changes:
            return
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO change_history
                    (detected_at, category, course_name, title, previous_value, new_value)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            c.detected_at or now,
                            c.category,
                            c.course_name,
                            c.title,
                            c.previous_value,
                            c.new_value,
                        )
                        for c in changes
                    ],
                )
                conn.commit()
            finally:
                self._close_if_file(conn)

    def load_changes(self, limit: int = 200, category: Optional[str] = None) -> List[ChangeEvent]:
        with self._lock:
            conn = self._connect()
            try:
                sql = "SELECT * FROM change_history"
                params: List[Any] = []
                if category:
                    sql += " WHERE category = ?"
                    params.append(category)
                sql += " ORDER BY id DESC LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()
                return [
                    ChangeEvent(
                        id=row["id"],
                        detected_at=row["detected_at"],
                        category=row["category"],
                        course_name=row["course_name"],
                        title=row["title"],
                        previous_value=row["previous_value"],
                        new_value=row["new_value"],
                    )
                    for row in rows
                ]
            finally:
                self._close_if_file(conn)

    def clear_changes(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM change_history")
                conn.commit()
            finally:
                self._close_if_file(conn)

    # --- Raw API Dumps (Developer Mode) ---

    def add_raw_dumps(self, dumps: List[RawApiDump], keep_limit: int = 200) -> None:
        if not dumps:
            return
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            conn = self._connect()
            try:
                conn.executemany(
                    """
                    INSERT INTO raw_dumps
                    (captured_at, wsfunction, transport_mode, status, latency_ms, payload_json, is_error)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            d.captured_at or now,
                            d.wsfunction,
                            d.transport_mode,
                            d.status,
                            d.latency_ms,
                            d.payload_json,
                            1 if d.is_error else 0,
                        )
                        for d in dumps
                    ],
                )
                conn.execute(
                    "DELETE FROM raw_dumps WHERE id NOT IN (SELECT id FROM raw_dumps ORDER BY id DESC LIMIT ?)",
                    (keep_limit,),
                )
                conn.commit()
            finally:
                self._close_if_file(conn)

    def load_raw_dumps(self, limit: int = 100, errors_only: bool = False) -> List[RawApiDump]:
        with self._lock:
            conn = self._connect()
            try:
                sql = "SELECT * FROM raw_dumps"
                params: List[Any] = []
                if errors_only:
                    sql += " WHERE is_error = 1"
                sql += " ORDER BY id DESC LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()
                return [
                    RawApiDump(
                        id=row["id"],
                        captured_at=row["captured_at"],
                        wsfunction=row["wsfunction"],
                        transport_mode=row["transport_mode"],
                        status=row["status"],
                        latency_ms=row["latency_ms"],
                        payload_json=row["payload_json"],
                        is_error=bool(row["is_error"]),
                    )
                    for row in rows
                ]
            finally:
                self._close_if_file(conn)

    def clear_raw_dumps(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM raw_dumps")
                conn.commit()
            finally:
                self._close_if_file(conn)

    def restore_raw_dumps(self, dumps: List[RawApiDump]) -> None:
        """Restore previously cleared raw dumps in original chronological order."""
        if not dumps:
            return
        self.add_raw_dumps(list(reversed(dumps)))

    def restore_changes(self, changes: List[ChangeEvent]) -> None:
        """Restore previously cleared change history entries in original order."""
        if not changes:
            return
        self.add_changes(list(reversed(changes)))

    # --- Logs ---

    def add_log(
        self,
        timestamp: str,
        level: str,
        logger_name: str,
        module: str,
        func_name: str,
        line_no: int,
        message: str,
        exception: Optional[str] = None,
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO logs
                    (timestamp, level, logger_name, module, func_name, line_no, message, exception)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (timestamp, level, logger_name, module, func_name, line_no, message, exception),
                )
                conn.execute(
                    "DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 3000)"
                )
                conn.commit()
            finally:
                self._close_if_file(conn)

    def load_logs(
        self, limit: int = 200, level: Optional[str] = None, search: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                sql = "SELECT * FROM logs WHERE 1=1"
                params: List[Any] = []
                if level and level != "TODOS":
                    sql += " AND level = ?"
                    params.append(level)
                if search:
                    sql += " AND (message LIKE ? OR module LIKE ? OR logger_name LIKE ?)"
                    pattern = f"%{search}%"
                    params.extend([pattern, pattern, pattern])
                sql += " ORDER BY id DESC LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()
                return [dict(row) for row in rows]
            finally:
                self._close_if_file(conn)

    # --- Leader Coordination ---

    def get_leader(self) -> Optional[Dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT instance_id, pid, last_used_at, heartbeat_at FROM instance_leader WHERE slot = 1"
                ).fetchone()
                return dict(row) if row is not None else None
            finally:
                self._close_if_file(conn)

    def upsert_leader(
        self,
        instance_id: str,
        pid: int,
        last_used_at: float,
        heartbeat_at: float,
    ) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT OR REPLACE INTO instance_leader
                    (slot, instance_id, pid, last_used_at, heartbeat_at)
                    VALUES (1, ?, ?, ?, ?)
                    """,
                    (instance_id, int(pid), float(last_used_at), float(heartbeat_at)),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                self._close_if_file(conn)

    def refresh_leader_heartbeat(self, instance_id: str, heartbeat_at: float) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE instance_leader
                    SET heartbeat_at = ?
                    WHERE slot = 1 AND instance_id = ?
                    """,
                    (float(heartbeat_at), instance_id),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                self._close_if_file(conn)

    def claim_leader_if_unchanged(
        self,
        expected_instance_id: str,
        new_instance_id: str,
        pid: int,
        now_ts: float,
    ) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT instance_id FROM instance_leader WHERE slot = 1"
                ).fetchone()
                if row is not None and row["instance_id"] != expected_instance_id:
                    conn.rollback()
                    return False
                conn.execute(
                    """
                    INSERT OR REPLACE INTO instance_leader
                    (slot, instance_id, pid, last_used_at, heartbeat_at)
                    VALUES (1, ?, ?, ?, ?)
                    """,
                    (new_instance_id, int(pid), float(now_ts), float(now_ts)),
                )
                conn.commit()
                return True
            except Exception:
                conn.rollback()
                raise
            finally:
                self._close_if_file(conn)

    def release_leader(self, instance_id: str) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "DELETE FROM instance_leader WHERE slot = 1 AND instance_id = ?",
                    (instance_id,),
                )
                conn.commit()
            finally:
                self._close_if_file(conn)
