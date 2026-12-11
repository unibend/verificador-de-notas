"""Moodle REST API transport implementations (Live UNETI client + Mock client)."""

from __future__ import annotations

import copy
import json
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, List, Optional

from .logger import get_logger
from .models import RawApiDump
from .paths import get_dumps_dir

try:
    import requests as _requests
except ImportError:  # pragma: no cover - fallback when requests isn't installed
    _requests = None

logger = get_logger("moodle_client")


class MoodleError(Exception):
    """Base exception for Moodle transport errors."""


class MoodleAuthError(MoodleError):
    """Raised when credentials or session token are invalid/expired."""


class MoodleNetworkError(MoodleError):
    """Raised when the UNETI server cannot be reached."""


class SyncCancelledError(Exception):
    """Raised when the user cancels an in-progress verification."""


class RateLimiter:
    """Thread-safe sliding-window rate limiter for Moodle API calls."""

    def __init__(self, calls_per_minute: int = 60):
        self.calls_per_minute = max(1, calls_per_minute)
        self.call_times: List[float] = []
        self._lock = threading.Lock()

    def wait_if_needed(self, cancel_event: Optional[threading.Event] = None) -> float:
        """Sleep only if 60s rate window is saturated; wake promptly if cancelled."""
        waited = 0.0
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise SyncCancelledError("Sincronización detenida por el usuario.")
            with self._lock:
                now = time.monotonic()
                self.call_times = [t for t in self.call_times if now - t < 60.0]
                if len(self.call_times) < self.calls_per_minute:
                    self.call_times.append(now)
                    return waited
                oldest = min(self.call_times)
                sleep_for = max(0.01, (oldest + 60.0) - now)
            if cancel_event is not None:
                if cancel_event.wait(timeout=sleep_for):
                    raise SyncCancelledError("Sincronización detenida por el usuario.")
            else:
                time.sleep(sleep_for)
            waited += sleep_for


class MoodleTransport(ABC):
    """Abstract Moodle Mobile API transport used by SyncService."""

    mode_name: str = "abstract"

    def __init__(self):
        self._captured_dumps: List[RawApiDump] = []
        self._dump_lock = threading.Lock()
        self._cancel_event: Optional[threading.Event] = None

    def set_cancel_event(self, cancel_event: Optional[threading.Event]) -> None:
        self._cancel_event = cancel_event

    def is_cancelled(self) -> bool:
        return self._cancel_event is not None and self._cancel_event.is_set()

    def check_cancelled(self) -> None:
        if self.is_cancelled():
            raise SyncCancelledError("Sincronización detenida por el usuario.")

    def pop_captured_dumps(self) -> List[RawApiDump]:
        with self._dump_lock:
            dumps = list(self._captured_dumps)
            self._captured_dumps.clear()
        return dumps

    def clear_captured_dumps(self) -> None:
        with self._dump_lock:
            self._captured_dumps.clear()

    def _record_dump(
        self,
        wsfunction: str,
        status: str,
        latency_ms: float,
        payload: Any,
        is_error: bool = False,
        write_error_file: bool = False,
    ) -> None:
        try:
            pretty = json.dumps(payload, indent=2, ensure_ascii=False)
        except (TypeError, ValueError):
            pretty = str(payload)

        dump = RawApiDump(
            wsfunction=wsfunction,
            transport_mode=self.mode_name,
            status=status,
            latency_ms=round(latency_ms, 2),
            payload_json=pretty,
            is_error=is_error,
            captured_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        )
        with self._dump_lock:
            self._captured_dumps.append(dump)

        if is_error and write_error_file:
            try:
                stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                safe_fn = wsfunction.replace("/", "_")
                out_path = get_dumps_dir() / f"error_{safe_fn}_{stamp}.json"
                out_path.write_text(
                    json.dumps(
                        {
                            "captured_at": dump.captured_at,
                            "wsfunction": wsfunction,
                            "transport_mode": self.mode_name,
                            "status": status,
                            "payload": payload,
                        },
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
            except OSError as exc:
                logger.warning(f"Could not write error dump file: {exc}")

    @abstractmethod
    def check_connectivity(self) -> bool:
        ...

    @abstractmethod
    def login(self, username: str, password: str) -> str:
        ...

    @abstractmethod
    def get_site_info(self, token: str) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_enrolled_courses(self, token: str, userid: int) -> List[Dict[str, Any]]:
        ...

    @abstractmethod
    def get_course_grades(self, token: str, course_id: int, userid: int) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_assignments(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_assignment_submission_status(self, token: str, assign_id: int, userid: int = 0) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_quizzes(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_calendar_events(self, token: str, timesort_from: int = 0, limitnum: int = 50) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_calendar_upcoming_view(self, token: str, course_id: int = 0) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_course_contents(self, token: str, course_id: int) -> List[Dict[str, Any]]:
        ...

    @abstractmethod
    def get_activities_completion_status(self, token: str, course_id: int, userid: int) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_course_blocks(self, token: str, course_id: int) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_glossaries(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_forums(self, token: str, course_ids: List[int]) -> List[Dict[str, Any]]:
        ...

    @abstractmethod
    def get_workshops(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        ...

    @abstractmethod
    def get_lessons(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        ...


class LiveMoodleClient(MoodleTransport):
    """Production client connecting directly to UNETI's Moodle Mobile API."""

    mode_name = "live"

    def __init__(
        self,
        base_url: str = "https://www.uneti.edu.ve/campus",
        calls_per_minute: int = 60,
        jitter_range: tuple[float, float] = (0.02, 0.08),
        timeout: int = 25,
    ):
        super().__init__()
        self.base_url = base_url.rstrip("/")
        self.login_url = f"{self.base_url}/login/token.php"
        self.api_url = f"{self.base_url}/webservice/rest/server.php"
        self.timeout = timeout
        self.jitter_range = jitter_range
        self.rate_limiter = RateLimiter(calls_per_minute=calls_per_minute)
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 13; SM-S918B) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/116.0.0.0 Mobile Safari/537.36"
            ),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        }
        self._thread_local = threading.local()

    def _get_session(self):
        if _requests is None:
            return None
        sess = getattr(self._thread_local, "session", None)
        if sess is None:
            sess = _requests.Session()
            sess.headers.update(self.headers)
            self._thread_local.session = sess
        return sess

    def _post_form(self, url: str, data: Dict[str, Any], timeout: int) -> Any:
        session = self._get_session()
        if session is not None:
            resp = session.post(url, data=data, timeout=timeout, verify=True)
            resp.raise_for_status()
            return resp.json()

        encoded = urllib.parse.urlencode(data).encode("utf-8")
        req = urllib.request.Request(url, data=encoded, headers=self.headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _get_status(self, url: str, timeout: int = 5) -> int:
        session = self._get_session()
        if session is not None:
            resp = session.get(url, timeout=timeout, verify=True)
            return resp.status_code
        req = urllib.request.Request(url, headers=self.headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status

    def check_connectivity(self) -> bool:
        for target in (self.base_url, "https://www.google.com"):
            self.check_cancelled()
            try:
                if self._get_status(target, timeout=5) < 500:
                    return True
            except Exception:
                self.check_cancelled()
                continue
        return False

    def login(self, username: str, password: str) -> str:
        payload = {
            "username": username,
            "password": password,
            "service": "moodle_mobile_app",
        }
        start = time.perf_counter()
        try:
            result = self._post_form(self.login_url, payload, timeout=30)
            latency_ms = (time.perf_counter() - start) * 1000
        except Exception as exc:
            latency_ms = (time.perf_counter() - start) * 1000
            self._record_dump("login/token.php", "NETWORK_ERROR", latency_ms, {"error": str(exc)}, True, True)
            raise MoodleNetworkError(f"No se pudo conectar con el servidor de UNETI: {exc}") from exc

        if isinstance(result, dict) and "token" in result:
            redacted = {k: ("[REDACTED]" if k in ("token", "privatetoken") else v) for k, v in result.items()}
            self._record_dump("login/token.php", "OK", latency_ms, redacted, False)
            return str(result["token"])

        err_msg = result.get("error", "Credenciales inválidas") if isinstance(result, dict) else "Respuesta inesperada"
        self._record_dump("login/token.php", "AUTH_ERROR", latency_ms, result, True, True)
        raise MoodleAuthError(str(err_msg))

    def _call_ws(self, token: str, wsfunction: str, params: Optional[Dict[str, Any]] = None) -> Any:
        self.check_cancelled()
        if not token:
            raise MoodleAuthError("No hay token de sesión configurado.")

        self.rate_limiter.wait_if_needed(cancel_event=self._cancel_event)
        if self.jitter_range[1] > 0:
            jitter = random.uniform(*self.jitter_range)
            if self._cancel_event is not None:
                if self._cancel_event.wait(timeout=jitter):
                    raise SyncCancelledError("Sincronización detenida por el usuario.")
            else:
                time.sleep(jitter)

        self.check_cancelled()
        data: Dict[str, Any] = {
            "wstoken": token,
            "wsfunction": wsfunction,
            "moodlewsrestformat": "json",
        }
        if params:
            for key, value in params.items():
                if isinstance(value, list):
                    for idx, item in enumerate(value):
                        data[f"{key}[{idx}]"] = item
                else:
                    data[key] = value

        start = time.perf_counter()
        try:
            result = self._post_form(self.api_url, data, timeout=self.timeout)
            latency_ms = (time.perf_counter() - start) * 1000
        except Exception as exc:
            self.check_cancelled()
            latency_ms = (time.perf_counter() - start) * 1000
            self._record_dump(wsfunction, "NETWORK_ERROR", latency_ms, {"error": str(exc)}, True, True)
            raise MoodleNetworkError(f"Error de red en {wsfunction}: {exc}") from exc

        self.check_cancelled()
        if isinstance(result, dict) and "exception" in result:
            error_code = str(result.get("errorcode", ""))
            error_msg = str(result.get("message", "Error desconocido de Moodle"))
            self._record_dump(wsfunction, f"MOODLE_ERROR:{error_code}", latency_ms, result, True, True)
            if error_code == "invalidtoken" or "token" in error_msg.lower():
                raise MoodleAuthError(error_msg)
            raise MoodleError(error_msg)

        self._record_dump(wsfunction, "OK", latency_ms, result, False)
        return result

    def get_site_info(self, token: str) -> Dict[str, Any]:
        res = self._call_ws(token, "core_webservice_get_site_info")
        return res if isinstance(res, dict) else {}

    def get_enrolled_courses(self, token: str, userid: int) -> List[Dict[str, Any]]:
        res = self._call_ws(token, "core_enrol_get_users_courses", {"userid": userid})
        return res if isinstance(res, list) else []

    def get_course_grades(self, token: str, course_id: int, userid: int) -> Dict[str, Any]:
        res = self._call_ws(
            token,
            "gradereport_user_get_grade_items",
            {"courseid": course_id, "userid": userid},
        )
        return res if isinstance(res, dict) else {}

    def get_assignments(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        res = self._call_ws(token, "mod_assign_get_assignments", {"courseids": course_ids})
        return res if isinstance(res, dict) else {}

    def get_assignment_submission_status(self, token: str, assign_id: int, userid: int = 0) -> Dict[str, Any]:
        params: Dict[str, Any] = {"assignid": assign_id}
        if userid:
            params["userid"] = userid
        res = self._call_ws(token, "mod_assign_get_submission_status", params)
        return res if isinstance(res, dict) else {}

    def get_quizzes(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        res = self._call_ws(token, "mod_quiz_get_quizzes_by_courses", {"courseids": course_ids})
        return res if isinstance(res, dict) else {}

    def get_calendar_events(self, token: str, timesort_from: int = 0, limitnum: int = 50) -> Dict[str, Any]:
        res = self._call_ws(
            token,
            "core_calendar_get_action_events_by_timesort",
            {"timesortfrom": timesort_from, "limitnum": limitnum},
        )
        return res if isinstance(res, dict) else {}

    def get_calendar_upcoming_view(self, token: str, course_id: int = 0) -> Dict[str, Any]:
        params = {"courseid": course_id} if course_id else {}
        res = self._call_ws(token, "core_calendar_get_calendar_upcoming_view", params)
        return res if isinstance(res, dict) else {}

    def get_course_contents(self, token: str, course_id: int) -> List[Dict[str, Any]]:
        res = self._call_ws(token, "core_course_get_contents", {"courseid": course_id})
        return res if isinstance(res, list) else []

    def get_activities_completion_status(self, token: str, course_id: int, userid: int) -> Dict[str, Any]:
        res = self._call_ws(
            token,
            "core_completion_get_activities_completion_status",
            {"courseid": course_id, "userid": userid},
        )
        return res if isinstance(res, dict) else {}

    def get_course_blocks(self, token: str, course_id: int) -> Dict[str, Any]:
        res = self._call_ws(token, "core_block_get_course_blocks", {"courseid": course_id})
        return res if isinstance(res, dict) else {}

    def get_glossaries(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        res = self._call_ws(token, "mod_glossary_get_glossaries_by_courses", {"courseids": course_ids})
        return res if isinstance(res, dict) else {}

    def get_forums(self, token: str, course_ids: List[int]) -> List[Dict[str, Any]]:
        res = self._call_ws(token, "mod_forum_get_forums_by_courses", {"courseids": course_ids})
        return res if isinstance(res, list) else []

    def get_workshops(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        res = self._call_ws(token, "mod_workshop_get_workshops_by_courses", {"courseids": course_ids})
        return res if isinstance(res, dict) else {}

    def get_lessons(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        res = self._call_ws(token, "mod_lesson_get_lessons_by_courses", {"courseids": course_ids})
        return res if isinstance(res, dict) else {}


class MockMoodleClient(MoodleTransport):
    """Deterministic in-memory Moodle API simulator for testing and dev workflows."""

    mode_name = "mock"

    def __init__(self, base_now: Optional[int] = None):
        super().__init__()
        self.base_now = int(base_now if base_now is not None else time.time())
        self.simulate_outage = False
        self.simulate_invalid_token = False
        self.valid_token = "mock-uneti-token-v4"
        self.step = 0
        self._state = self._build_initial_fixture()

    def _build_initial_fixture(self) -> Dict[str, Any]:
        now = self.base_now
        courses = [
            {"id": 101, "fullname": "Algoritmos y Programación II", "shortname": "ALG-202"},
            {"id": 102, "fullname": "Redes de Telecomunicaciones I", "shortname": "RED-301"},
            {"id": 103, "fullname": "Bases de Datos Relacionales", "shortname": "BDD-204"},
        ]
        grades_by_course = {
            101: {
                "usergrades": [
                    {
                        "courseid": 101,
                        "userid": 42,
                        "gradeitems": [
                            {
                                "id": 1001,
                                "itemname": "Parcial 1: Estructuras Lineales",
                                "graderaw": 17.5,
                                "grademax": 20.0,
                                "grademin": 0.0,
                                "percentageformatted": "87.5 %",
                                "gradedategraded": now - 10 * 86400,
                            },
                            {
                                "id": 1002,
                                "itemname": "Laboratorio 2: Árboles Binarios",
                                "graderaw": None,
                                "grademax": 20.0,
                                "grademin": 0.0,
                                "percentageformatted": "-",
                                "gradedategraded": None,
                            },
                        ],
                    }
                ]
            },
            102: {
                "usergrades": [
                    {
                        "courseid": 102,
                        "userid": 42,
                        "gradeitems": [
                            {
                                "id": 2001,
                                "itemname": "Informe Modelo OSI y TCP/IP",
                                "graderaw": 15.0,
                                "grademax": 20.0,
                                "grademin": 0.0,
                                "percentageformatted": "75.0 %",
                                "gradedategraded": now - 5 * 86400,
                            },
                            {
                                "id": 2002,
                                "itemname": "Práctica Packet Tracer: Subnetting",
                                "graderaw": 18.0,
                                "grademax": 20.0,
                                "grademin": 0.0,
                                "percentageformatted": "90.0 %",
                                "gradedategraded": now - 2 * 86400,
                            },
                        ],
                    }
                ]
            },
            103: {
                "usergrades": [
                    {
                        "courseid": 103,
                        "userid": 42,
                        "gradeitems": [
                            {
                                "id": 3001,
                                "itemname": "Diseño Entidad-Relación",
                                "graderaw": 19.0,
                                "grademax": 20.0,
                                "grademin": 0.0,
                                "percentageformatted": "95.0 %",
                                "gradedategraded": now - 3 * 86400,
                            }
                        ],
                    }
                ]
            },
        }
        assignments = {
            "courses": [
                {
                    "id": 101,
                    "fullname": "Algoritmos y Programación II",
                    "assignments": [
                        {
                            "id": 501,
                            "cmid": 9501,
                            "course": 101,
                            "name": "Laboratorio 2: Árboles Binarios",
                            "duedate": now + 18 * 3600,  # Due within 48h
                            "cutoffdate": now + 30 * 3600,
                            "allowsubmissionsfromdate": now - 7 * 86400,
                            "timemodified": now - 86400,
                            "intro": "<p>Implementar inserción, recorrido y balanceo AVL en Python.</p>",
                        },
                        {
                            "id": 502,
                            "cmid": 9502,
                            "course": 101,
                            "name": "Taller 1: Complejidad Asintótica",
                            "duedate": now - 6 * 3600,  # Overdue
                            "cutoffdate": 0,
                            "allowsubmissionsfromdate": now - 10 * 86400,
                            "timemodified": now - 2 * 86400,
                            "intro": "<p>Análisis Big-O de algoritmos recursivos.</p>",
                        },
                    ],
                },
                {
                    "id": 102,
                    "fullname": "Redes de Telecomunicaciones I",
                    "assignments": [
                        {
                            "id": 601,
                            "cmid": 9601,
                            "course": 102,
                            "name": "Proyecto VLAN y Enrutamiento Inter-VLAN",
                            "duedate": now + 4 * 86400,  # This week
                            "cutoffdate": now + 5 * 86400,
                            "allowsubmissionsfromdate": now - 3 * 86400,
                            "timemodified": now - 3600,
                            "intro": "<p>Entregar topología .pkt y memoria técnica en PDF.</p>",
                        }
                    ],
                },
                {
                    "id": 103,
                    "fullname": "Bases de Datos Relacionales",
                    "assignments": [
                        {
                            "id": 701,
                            "cmid": 9701,
                            "course": 103,
                            "name": "Normalización 3FN y Consultas SQL",
                            "duedate": now + 11 * 86400,  # Upcoming
                            "cutoffdate": 0,
                            "allowsubmissionsfromdate": now - 86400,
                            "timemodified": now - 7200,
                            "intro": "<p>Script SQL comentado con consultas JOIN y vistas.</p>",
                        }
                    ],
                },
            ],
            "warnings": [],
        }
        quizzes = {
            "quizzes": [
                {
                    "id": 801,
                    "coursemodule": 9801,
                    "course": 102,
                    "name": "Cuestionario 2: Capa de Enlace y Switching",
                    "timeopen": now - 86400,
                    "timeclose": now + 36 * 3600,
                    "timemodified": now - 43200,
                    "intro": "<p>Evaluación teórica de 20 minutos, 1 intento.</p>",
                }
            ],
            "warnings": [],
        }
        calendar = {
            "events": [
                {
                    "id": 9001,
                    "name": "Defensa Oral Proyecto SQL",
                    "description": "<p>Exposición síncrona por aula virtual.</p>",
                    "courseid": 103,
                    "component": "mod_forum",
                    "eventtype": "course",
                    "instance": 9001,
                    "timestart": now + 9 * 86400,
                    "timesort": now + 9 * 86400,
                    "timemodified": now - 3600,
                    "url": "https://www.uneti.edu.ve/campus/calendar/view.php?view=day",
                }
            ],
            "warnings": [],
        }
        submission_statuses = {
            501: {"lastattempt": {"submission": {"status": "new"}}},
            502: {"lastattempt": {"submission": {"status": "submitted"}}},
            601: {"lastattempt": {"submission": {"status": "new"}}},
            701: {"lastattempt": {"submission": {"status": "submitted"}}},
        }
        glossaries = {
            "glossaries": [
                {
                    "id": 401,
                    "coursemodule": 9401,
                    "course": 101,
                    "name": "Glosario 1: Términos de Complejidad Algorítmica",
                    "intro": "<p>Aportar al menos 3 definiciones con ejemplos.</p>",
                    "assesstimefinish": now + 30 * 3600,
                    "timemodified": now - 7200,
                }
            ],
            "warnings": [],
        }
        forums = [
            {
                "id": 451,
                "cmid": 9451,
                "course": 102,
                "name": "Foro 1: Protocolos de Enrutamiento Dinámico",
                "intro": "<p>Debatir ventajas de OSPF frente a RIPv2.</p>",
                "duedate": now + 3 * 86400,
                "cutoffdate": now + 4 * 86400,
                "timemodified": now - 5400,
            }
        ]
        workshops = {
            "workshops": [
                {
                    "id": 471,
                    "coursemodule": 9471,
                    "course": 103,
                    "name": "Taller Colaborativo: Normalización",
                    "intro": "<p>Subir diagrama y coevaluar a 2 compañeros.</p>",
                    "submissionend": now + 6 * 86400,
                    "assessmentend": now + 9 * 86400,
                    "timemodified": now - 10800,
                }
            ],
            "warnings": [],
        }
        lessons = {
            "lessons": [
                {
                    "id": 491,
                    "coursemodule": 9491,
                    "course": 102,
                    "name": "Lección Interactiva: Subnetting VLSM",
                    "intro": "<p>Completar las preguntas de verificación.</p>",
                    "available": now - 86400,
                    "deadline": now + 5 * 86400,
                    "timemodified": now - 3600,
                }
            ],
            "warnings": [],
        }
        course_blocks = {
            101: {
                "blocks": [
                    {
                        "instanceid": 158688,
                        "name": "html",
                        "visible": True,
                        "contents": {
                            "title": "Enlace al canal o grupo de Telegram",
                            "content": (
                                '<p>Comunícate con tu profesor e interactúa en los encuentros síncronos</p>'
                                '<p><a href="https://t.me/+MockAlgoritmosUNETI" target="_blank">Unirse a Telegram</a></p>'
                            ),
                        },
                    }
                ],
                "warnings": [],
            },
            102: {
                "blocks": [
                    {
                        "instanceid": 158901,
                        "name": "html",
                        "visible": True,
                        "contents": {
                            "title": "Grupo de WhatsApp de la materia",
                            "content": (
                                '<p>Canal de coordinación:</p>'
                                '<p><a href="https://chat.whatsapp.com/MockRedesUNETI">Entrar al grupo</a></p>'
                            ),
                        },
                    }
                ],
                "warnings": [],
            },
            103: {"blocks": [], "warnings": []},
        }
        course_contents = {
            101: [
                {
                    "id": 1,
                    "name": "Unidad I",
                    "modules": [
                        {
                            "id": 9401,
                            "instance": 401,
                            "modname": "glossary",
                            "name": "Glosario 1: Términos de Complejidad Algorítmica",
                            "url": "https://www.uneti.edu.ve/campus/mod/glossary/view.php?id=9401",
                            "dates": [{"label": "Cierre:", "timestamp": now + 30 * 3600}],
                        }
                    ],
                }
            ],
            102: [],
            103: [],
        }
        completion_statuses = {
            101: {"statuses": [{"cmid": 9401, "state": 0, "timecompleted": 0}]},
            102: {"statuses": []},
            103: {"statuses": []},
        }
        calendar_upcoming = {"events": []}
        return {
            "site_info": {
                "userid": 42,
                "username": "estudiante.uneti",
                "fullname": "Estudiante Demo UNETI",
                "sitename": "Campus Virtual UNETI (Mock)",
            },
            "courses": courses,
            "grades": grades_by_course,
            "assignments": assignments,
            "submission_statuses": submission_statuses,
            "quizzes": quizzes,
            "glossaries": glossaries,
            "forums": forums,
            "workshops": workshops,
            "lessons": lessons,
            "course_blocks": course_blocks,
            "course_contents": course_contents,
            "completion_statuses": completion_statuses,
            "calendar": calendar,
            "calendar_upcoming": calendar_upcoming,
        }

    def inject_sample_changes(self) -> str:
        """Mutate mock server data to trigger grade, deadline, link, and new event notifications."""
        self.step += 1
        now = self.base_now + self.step * 600

        if self.step % 2 == 1:
            # Grade published for Lab 2 + deadline shifted for Redes + glossary shifted + group link updated + new forum event
            lab_item = self._state["grades"][101]["usergrades"][0]["gradeitems"][1]
            lab_item["graderaw"] = 18.5
            lab_item["percentageformatted"] = "92.5 %"
            lab_item["gradedategraded"] = now

            redes_assign = self._state["assignments"]["courses"][1]["assignments"][0]
            redes_assign["duedate"] += 2 * 86400
            redes_assign["timemodified"] = now

            # Also shift deadline on already-submitted assignment 701 to verify notifications fire even when hidden
            submitted_assign = self._state["assignments"]["courses"][2]["assignments"][0]
            submitted_assign["duedate"] += 86400
            submitted_assign["timemodified"] = now

            # Shift glossary assessment end date
            glossary = self._state["glossaries"]["glossaries"][0]
            glossary["assesstimefinish"] += 12 * 3600
            glossary["timemodified"] = now

            # Update course 101 Telegram link to trigger course_link_updated
            block_contents = self._state["course_blocks"][101]["blocks"][0]["contents"]
            block_contents["content"] = (
                '<p>Nuevo enlace actualizado:</p>'
                f'<p><a href="https://t.me/+MockAlgoritmosV{self.step}">Unirse a Telegram</a></p>'
            )

            self._state["calendar"]["events"].append(
                {
                    "id": 9100 + self.step,
                    "name": f"Foro Evaluado #{self.step}: Seguridad en Redes",
                    "description": "<p>Participación obligatoria con 2 réplicas.</p>",
                    "courseid": 102,
                    "component": "mod_forum",
                    "eventtype": "due",
                    "instance": 9100 + self.step,
                    "timestart": now + 5 * 86400,
                    "timesort": now + 5 * 86400,
                    "timemodified": now,
                    "url": "https://www.uneti.edu.ve/campus/mod/forum/view.php",
                }
            )
            return "Simulación: nota en Algoritmos, prórrogas, enlace de grupo actualizado y nuevo evento."

        # Second cycle: update existing grade + mark Lab 2 as submitted + add new assignment
        osi_item = self._state["grades"][102]["usergrades"][0]["gradeitems"][0]
        osi_item["graderaw"] = 17.0
        osi_item["percentageformatted"] = "85.0 %"
        osi_item["gradedategraded"] = now

        self._state["submission_statuses"][501] = {"lastattempt": {"submission": {"status": "submitted"}}}

        new_id = 750 + self.step
        self._state["submission_statuses"][new_id] = {"lastattempt": {"submission": {"status": "new"}}}
        self._state["assignments"]["courses"][2]["assignments"].append(
            {
                "id": new_id,
                "cmid": 9750 + self.step,
                "course": 103,
                "name": f"Práctica #{self.step}: Índices y Triggers",
                "duedate": now + 3 * 86400,
                "cutoffdate": 0,
                "allowsubmissionsfromdate": now,
                "timemodified": now,
                "intro": "<p>Implementar triggers de auditoría en PostgreSQL.</p>",
            }
        )
        return "Simulación: calificación actualizada en Redes, entrega marcada en Algoritmos y nueva práctica."

    def _guard_state(self, wsfunction: str, token: str) -> None:
        self.check_cancelled()
        if self.simulate_outage:
            err = {"error": "Simulated server outage"}
            self._record_dump(wsfunction, "MOCK_OUTAGE", 12.0, err, True, True)
            raise MoodleNetworkError("Servidor UNETI no disponible (simulación de caída).")
        if self.simulate_invalid_token or token != self.valid_token:
            err = {"exception": "moodle_exception", "errorcode": "invalidtoken", "message": "Token inválido o expirado"}
            self._record_dump(wsfunction, "MOCK_INVALID_TOKEN", 8.0, err, True, True)
            raise MoodleAuthError("Token inválido o expirado (simulación).")

    def check_connectivity(self) -> bool:
        self.check_cancelled()
        return not self.simulate_outage

    def login(self, username: str, password: str) -> str:
        if self.simulate_outage:
            self._record_dump("login/token.php", "MOCK_OUTAGE", 10.0, {"error": "Outage"}, True, True)
            raise MoodleNetworkError("Servidor UNETI no disponible.")
        self._record_dump(
            "login/token.php",
            "OK",
            15.0,
            {"token": "[REDACTED]", "username": username},
            False,
        )
        self.simulate_invalid_token = False
        return self.valid_token

    def get_site_info(self, token: str) -> Dict[str, Any]:
        self._guard_state("core_webservice_get_site_info", token)
        data = copy.deepcopy(self._state["site_info"])
        self._record_dump("core_webservice_get_site_info", "OK", 11.0, data, False)
        return data

    def get_enrolled_courses(self, token: str, userid: int) -> List[Dict[str, Any]]:
        self._guard_state("core_enrol_get_users_courses", token)
        data = copy.deepcopy(self._state["courses"])
        self._record_dump("core_enrol_get_users_courses", "OK", 14.0, data, False)
        return data

    def get_course_grades(self, token: str, course_id: int, userid: int) -> Dict[str, Any]:
        self._guard_state("gradereport_user_get_grade_items", token)
        data = copy.deepcopy(self._state["grades"].get(course_id, {"usergrades": []}))
        self._record_dump("gradereport_user_get_grade_items", "OK", 16.0, data, False)
        return data

    def get_assignments(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        self._guard_state("mod_assign_get_assignments", token)
        data = copy.deepcopy(self._state["assignments"])
        self._record_dump("mod_assign_get_assignments", "OK", 18.0, data, False)
        return data

    def get_assignment_submission_status(self, token: str, assign_id: int, userid: int = 0) -> Dict[str, Any]:
        self._guard_state("mod_assign_get_submission_status", token)
        data = copy.deepcopy(
            self._state["submission_statuses"].get(assign_id, {"lastattempt": {"submission": {"status": "new"}}})
        )
        self._record_dump("mod_assign_get_submission_status", "OK", 9.0, data, False)
        return data

    def get_quizzes(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        self._guard_state("mod_quiz_get_quizzes_by_courses", token)
        data = copy.deepcopy(self._state["quizzes"])
        self._record_dump("mod_quiz_get_quizzes_by_courses", "OK", 13.0, data, False)
        return data

    def get_calendar_events(self, token: str, timesort_from: int = 0, limitnum: int = 50) -> Dict[str, Any]:
        self._guard_state("core_calendar_get_action_events_by_timesort", token)
        data = copy.deepcopy(self._state["calendar"])
        self._record_dump("core_calendar_get_action_events_by_timesort", "OK", 12.0, data, False)
        return data

    def get_calendar_upcoming_view(self, token: str, course_id: int = 0) -> Dict[str, Any]:
        self._guard_state("core_calendar_get_calendar_upcoming_view", token)
        data = copy.deepcopy(self._state["calendar_upcoming"])
        self._record_dump("core_calendar_get_calendar_upcoming_view", "OK", 9.0, data, False)
        return data

    def get_course_contents(self, token: str, course_id: int) -> List[Dict[str, Any]]:
        self._guard_state("core_course_get_contents", token)
        data = copy.deepcopy(self._state["course_contents"].get(course_id, []))
        self._record_dump("core_course_get_contents", "OK", 11.0, data, False)
        return data

    def get_activities_completion_status(self, token: str, course_id: int, userid: int) -> Dict[str, Any]:
        self._guard_state("core_completion_get_activities_completion_status", token)
        data = copy.deepcopy(self._state["completion_statuses"].get(course_id, {"statuses": []}))
        self._record_dump("core_completion_get_activities_completion_status", "OK", 8.0, data, False)
        return data

    def get_course_blocks(self, token: str, course_id: int) -> Dict[str, Any]:
        self._guard_state("core_block_get_course_blocks", token)
        data = copy.deepcopy(self._state["course_blocks"].get(course_id, {"blocks": [], "warnings": []}))
        self._record_dump("core_block_get_course_blocks", "OK", 10.0, data, False)
        return data

    def get_glossaries(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        self._guard_state("mod_glossary_get_glossaries_by_courses", token)
        data = copy.deepcopy(self._state["glossaries"])
        self._record_dump("mod_glossary_get_glossaries_by_courses", "OK", 9.0, data, False)
        return data

    def get_forums(self, token: str, course_ids: List[int]) -> List[Dict[str, Any]]:
        self._guard_state("mod_forum_get_forums_by_courses", token)
        data = copy.deepcopy(self._state["forums"])
        self._record_dump("mod_forum_get_forums_by_courses", "OK", 9.0, data, False)
        return data

    def get_workshops(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        self._guard_state("mod_workshop_get_workshops_by_courses", token)
        data = copy.deepcopy(self._state["workshops"])
        self._record_dump("mod_workshop_get_workshops_by_courses", "OK", 9.0, data, False)
        return data

    def get_lessons(self, token: str, course_ids: List[int]) -> Dict[str, Any]:
        self._guard_state("mod_lesson_get_lessons_by_courses", token)
        data = copy.deepcopy(self._state["lessons"])
        self._record_dump("mod_lesson_get_lessons_by_courses", "OK", 9.0, data, False)
        return data
