"""Headless self-test suite exercising core models, diffing, mock API, and SQLite storage."""

from __future__ import annotations

import os
import sqlite3
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from app.core.auth import AuthManager
from app.core.desktop_integration import ensure_linux_desktop_entry
from app.core.leader import LeaderCoordinator
from app.core.logger import SecureFormatter
from app.core.models import (
    AppPreferences,
    build_course_summaries,
    classify_event_bucket,
    grades_to_csv_string,
    validate_credentials,
)
from app.core.moodle_client import LiveMoodleClient, MockMoodleClient, RateLimiter
from app.core.paths import get_db_path, get_mock_db_path
from app.core.sound_engine import (
    import_custom_melody,
    parse_json_melody,
    parse_midi_melody,
    resolve_sound_file,
    sample_json_melody_text,
)
from app.core.storage import StorageRepository
from app.core.sync_service import SyncService, extract_course_channel_info


class TestCredentialAndLoggingSecurity(unittest.TestCase):
    def test_valid_credentials(self):
        user, pwd = validate_credentials("  juan.perez@uneti.edu.ve  ", "ClaveSegura2026")
        self.assertEqual(user, "juan.perez@uneti.edu.ve")
        self.assertEqual(pwd, "ClaveSegura2026")

    def test_rejects_weak_and_invalid_credentials(self):
        with self.assertRaises(ValueError):
            validate_credentials("ab", "ClaveSegura2026")
        with self.assertRaises(ValueError):
            validate_credentials("user<script>", "ClaveSegura2026")
        with self.assertRaises(ValueError):
            validate_credentials("juan.perez", "123456")

    def test_log_sanitizer_redacts_tokens_and_passwords(self):
        raw = 'Request wstoken="abcdef1234567890" password=mySecretValue username=student1'
        sanitized = SecureFormatter.sanitize_text(raw)
        self.assertNotIn("abcdef1234567890", sanitized)
        self.assertNotIn("mySecretValue", sanitized)
        self.assertNotIn("student1", sanitized)
        self.assertIn("[REDACTED]", sanitized)


class TestEventsSortingAndSummaries(unittest.TestCase):
    def test_event_buckets(self):
        now = 1_700_000_000
        self.assertEqual(classify_event_bucket(now - 3600, "pending", now=now), "overdue")
        self.assertEqual(classify_event_bucket(now + 12 * 3600, "pending", now=now), "due_soon")
        self.assertEqual(classify_event_bucket(now + 4 * 86400, "pending", now=now), "this_week")
        self.assertEqual(classify_event_bucket(now + 14 * 86400, "pending", now=now), "upcoming")
        self.assertEqual(classify_event_bucket(now + 3600, "submitted", now=now), "submitted")
        self.assertEqual(classify_event_bucket(None, "pending", now=now), "no_date")


class TestSyncServiceWithMockMoodle(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_data_dir = os.environ.get("VERIFICADOR_DATA_DIR")
        os.environ["VERIFICADOR_DATA_DIR"] = self._tmp.name
        self.repo = StorageRepository(db_path=":memory:")
        self.now = 1_700_000_000
        self.mock = MockMoodleClient(base_now=self.now)
        self.auth = AuthManager(use_keyring=False)
        self.service = SyncService(self.repo, self.mock)

    def tearDown(self):
        if self._old_data_dir is None:
            os.environ.pop("VERIFICADOR_DATA_DIR", None)
        else:
            os.environ["VERIFICADOR_DATA_DIR"] = self._old_data_dir
        self._tmp.cleanup()

    def test_initial_sync_and_chronological_events(self):
        token = self.mock.login("estudiante.uneti", "ClaveSegura2026")
        self.auth.store_token("estudiante.uneti", token)
        self.assertEqual(self.auth.get_token("estudiante.uneti"), token)

        result = self.service.run_sync(token, now_ts=self.now)
        self.assertTrue(result.success)
        self.assertTrue(result.is_initial_sync)
        self.assertEqual(len(result.courses), 3)
        self.assertEqual(len(result.grades), 5)
        self.assertGreaterEqual(len(result.events), 6)
        self.assertEqual(result.changes, [])

        # Verify chronological ordering of events
        dated = [e.due_at for e in result.events if e.due_at]
        self.assertEqual(dated, sorted(dated))

        # Verify course summaries & CSV export
        summaries = build_course_summaries(result.grades)
        self.assertEqual(len(summaries), 3)
        csv_text = grades_to_csv_string(result.grades)
        self.assertIn("Algoritmos y Programación II", csv_text)
        self.assertIn("Sin calificar", csv_text)

    def test_detects_grade_and_deadline_changes_on_subsequent_sync(self):
        token = self.mock.login("estudiante.uneti", "ClaveSegura2026")
        first = self.service.run_sync(token, now_ts=self.now)
        self.assertTrue(first.success)

        # Mutate mock server: publish new grade, shift assignment deadline, add new forum event
        self.mock.inject_sample_changes()
        second = self.service.run_sync(token, now_ts=self.now + 600)
        self.assertTrue(second.success)
        self.assertFalse(second.is_initial_sync)

        categories = {c.category for c in second.changes}
        self.assertIn("grade_new", categories)
        self.assertIn("event_deadline_changed", categories)
        self.assertIn("event_new", categories)

        # Verify persistence in change_history and raw_dumps
        stored_changes = self.repo.load_changes()
        self.assertGreaterEqual(len(stored_changes), 3)
        dumps = self.repo.load_raw_dumps()
        self.assertGreater(len(dumps), 0)

    def test_outage_and_invalid_token_create_error_dumps(self):
        token = self.mock.login("estudiante.uneti", "ClaveSegura2026")

        self.mock.simulate_outage = True
        outage_res = self.service.run_sync(token, now_ts=self.now)
        self.assertFalse(outage_res.success)
        self.assertFalse(outage_res.token_expired)

        self.mock.simulate_outage = False
        self.mock.simulate_invalid_token = True
        auth_res = self.service.run_sync(token, now_ts=self.now)
        self.assertFalse(auth_res.success)
        self.assertTrue(auth_res.token_expired)

        # Confirm error dump files were written to dumps directory
        dump_files = list((Path(self._tmp.name) / "dumps").glob("error_*.json"))
        self.assertGreater(len(dump_files), 0)

    def test_preferences_roundtrip(self):
        prefs = AppPreferences(
            theme="light",
            auto_sync_enabled=True,
            sync_interval_minutes=15,
            show_submitted_assignments=False,
            developer_mode=True,
            use_mock_transport=True,
            active_username="estudiante.uneti",
            dashboard_view_mode="list",
        )
        self.repo.save_preferences(prefs)
        loaded = self.repo.load_preferences()
        self.assertEqual(loaded, prefs)

    def test_submission_status_synced_and_submitted_changes_notify(self):
        token = self.mock.login("estudiante.uneti", "ClaveSegura2026")
        first = self.service.run_sync(token, now_ts=self.now)
        self.assertTrue(first.success)

        by_uid = {ev.event_uid: ev for ev in first.events}
        self.assertEqual(by_uid["assign:501"].submission_status, "pending")
        self.assertEqual(by_uid["assign:502"].submission_status, "submitted")
        self.assertEqual(by_uid["assign:701"].submission_status, "submitted")

        # Cycle 1 shifts deadline on submitted assign:701 — change must still be detected
        self.mock.inject_sample_changes()
        second = self.service.run_sync(token, now_ts=self.now + 600)
        self.assertTrue(second.success)
        changed_titles = {(c.category, c.title) for c in second.changes}
        self.assertIn(("event_deadline_changed", "Normalización 3FN y Consultas SQL"), changed_titles)

        # Cycle 2 marks assign:501 as submitted — status change must be detected
        self.mock.inject_sample_changes()
        third = self.service.run_sync(token, now_ts=self.now + 1200)
        self.assertTrue(third.success)
        third_categories = {(c.category, c.title) for c in third.changes}
        self.assertIn(("event_status_changed", "Laboratorio 2: Árboles Binarios"), third_categories)

    def test_undo_restore_for_changes_and_raw_dumps(self):
        token = self.mock.login("estudiante.uneti", "ClaveSegura2026")
        self.service.run_sync(token, now_ts=self.now)
        self.mock.inject_sample_changes()
        self.service.run_sync(token, now_ts=self.now + 600)

        changes_backup = self.repo.load_changes()
        dumps_backup = self.repo.load_raw_dumps()
        self.assertGreater(len(changes_backup), 0)
        self.assertGreater(len(dumps_backup), 0)

        self.repo.clear_changes()
        self.repo.clear_raw_dumps()
        self.assertEqual(self.repo.load_changes(), [])
        self.assertEqual(self.repo.load_raw_dumps(), [])

        self.repo.restore_changes(changes_backup)
        self.repo.restore_raw_dumps(dumps_backup)
        self.assertEqual(len(self.repo.load_changes()), len(changes_backup))
        self.assertEqual(len(self.repo.load_raw_dumps()), len(dumps_backup))

    def test_live_and_mock_database_paths_are_isolated(self):
        self.assertNotEqual(get_db_path(), get_mock_db_path())

    def test_expanded_activities_and_course_channel_links(self):
        token = self.mock.login("estudiante.uneti", "ClaveSegura2026")
        first = self.service.run_sync(token, now_ts=self.now)
        self.assertTrue(first.success)

        # Verify glossaries, forums, workshops, and lessons were all normalized
        event_types = {ev.event_type for ev in first.events}
        self.assertTrue({"assign", "quiz", "glossary", "forum", "workshop", "lesson"}.issubset(event_types))

        # Verify Telegram, WhatsApp, and missing-link course blocks were persisted
        courses_by_id = {c.course_id: c for c in self.repo.load_courses()}
        self.assertEqual(courses_by_id[101].channel_platform, "Telegram")
        self.assertIn("t.me/", courses_by_id[101].channel_url)
        self.assertEqual(courses_by_id[102].channel_platform, "WhatsApp")
        self.assertEqual(courses_by_id[103].channel_url, "")

        # Cycle 1 updates course 101 link and shifts glossary deadline -> must trigger notifications
        self.mock.inject_sample_changes()
        second = self.service.run_sync(token, now_ts=self.now + 600)
        self.assertTrue(second.success)
        changed = {(c.category, c.course_name) for c in second.changes}
        self.assertIn(("course_link_updated", "Algoritmos y Programación II"), changed)

    def test_extract_course_channel_info_supports_any_link_in_block(self):
        payload = {
            "blocks": [
                {
                    "instanceid": 158688,
                    "name": "html",
                    "visible": True,
                    "contents": {
                        "title": "Enlace al canal o grupo de Telegram",
                        "content": (
                            '<p><a href="https://t.me/+ym7cdoFQFMMxY2Ux">'
                            '<img src="https://www.uneti.edu.ve/campus/pluginfile.php/233804/block_html/content/enlace.gif">'
                            "</a></p>"
                        ),
                    },
                }
            ]
        }
        url, title, platform = extract_course_channel_info(payload)
        self.assertEqual(url, "https://t.me/+ym7cdoFQFMMxY2Ux")
        self.assertEqual(title, "Enlace al canal o grupo de Telegram")
        self.assertEqual(platform, "Telegram")

        discord_payload = {
            "blocks": [
                {
                    "name": "html",
                    "visible": True,
                    "contents": {
                        "title": "Canal de comunicación",
                        "content": '<p><a href="https://discord.gg/uneti2026">Discord</a></p>',
                    },
                }
            ]
        }
        d_url, _, d_plat = extract_course_channel_info(discord_payload)
        self.assertEqual(d_url, "https://discord.gg/uneti2026")
        self.assertEqual(d_plat, "Discord")

    def test_sound_engine_presets_json_and_midi_import(self):
        preset_wav = resolve_sound_file("lavadora_clasica", volume=80)
        self.assertTrue(preset_wav.exists())
        with wave.open(str(preset_wav), "rb") as wf:
            self.assertGreater(wf.getnframes(), 1000)

        # JSON melody chart import
        notes = parse_json_melody(sample_json_melody_text())
        self.assertEqual(len(notes), 4)
        json_path = Path(self._tmp.name) / "tune.json"
        json_path.write_text(sample_json_melody_text(), encoding="utf-8")
        imported_json_wav = import_custom_melody(json_path, volume=75)
        self.assertTrue(imported_json_wav.exists())

        # Minimal valid Standard MIDI File (SMF format 0, 480 TPQN, C5 + E5 notes)
        track_events = bytes([
            0x00, 0x90, 72, 100,   # delta 0, Note On C5
            0x83, 0x60, 0x80, 72, 0x00,  # delta 480, Note Off C5
            0x00, 0x90, 76, 100,   # delta 0, Note On E5
            0x83, 0x60, 0x80, 76, 0x00,  # delta 480, Note Off E5
            0x00, 0xFF, 0x2F, 0x00,      # End of Track
        ])
        midi_bytes = (
            b"MThd"
            + struct.pack(">IHHH", 6, 0, 1, 480)
            + b"MTrk"
            + struct.pack(">I", len(track_events))
            + track_events
        )
        parsed_midi = parse_midi_melody(midi_bytes)
        self.assertEqual([n for n, _ in parsed_midi if n is not None], [72, 76])
        mid_path = Path(self._tmp.name) / "chime.mid"
        mid_path.write_bytes(midi_bytes)
        imported_midi_wav = import_custom_melody(mid_path, volume=90)
        self.assertTrue(imported_midi_wav.exists())

    def test_linux_desktop_entry_generation(self):
        fake_root = Path(self._tmp.name) / "app"
        fake_root.mkdir(parents=True, exist_ok=True)
        (fake_root / "icon.png").write_bytes(b"PNG")
        (fake_root / "run.py").write_text("print('ok')\n", encoding="utf-8")
        xdg = Path(self._tmp.name) / "xdg_data"
        desktop_file = ensure_linux_desktop_entry(fake_root, xdg_data_home=xdg)
        if desktop_file is not None:
            text = desktop_file.read_text(encoding="utf-8")
            self.assertIn("StartupWMClass=VerificadorNotas", text)
            self.assertTrue((xdg / "icons" / "hicolor" / "256x256" / "apps" / "VerificadorNotas.png").exists())

    def test_rate_limiter_allows_initial_burst_and_mobile_defaults(self):
        limiter = RateLimiter(calls_per_minute=5)
        for _ in range(5):
            self.assertEqual(limiter.wait_if_needed(), 0.0)
        client = LiveMoodleClient()
        self.assertGreaterEqual(client.rate_limiter.calls_per_minute, 40)

    def test_extract_course_channel_info_supports_live_moodle_configs_array(self):
        live_payload = {
            "blocks": [
                {
                    "instanceid": 158688,
                    "name": "html",
                    "visible": True,
                    "configs": [
                        {"name": "title", "value": '"Enlace al canal o grupo de Telegram"', "type": "instance"},
                        {"name": "format", "value": '"1"', "type": "instance"},
                        {
                            "name": "text",
                            "value": (
                                '"<p>Comun\\u00edcate con tu profesor<\\/p>\\r\\n'
                                '<p><a title=\\"https:\\/\\/t.me\\/+ym7cdoFQFMMxY2Ux\\" '
                                'href=\\"https:\\/\\/t.me\\/+ym7cdoFQFMMxY2Ux\\" target=\\"_blank\\">'
                                '<img src=\\"https:\\/\\/www.uneti.edu.ve\\/campus\\/pluginfile.php\\/233804\\/block_html\\/content\\/enlace.gif\\">'
                                '<\\/a><\\/p>"'
                            ),
                            "type": "instance",
                        },
                    ],
                }
            ]
        }
        url, title, platform = extract_course_channel_info(live_payload)
        self.assertEqual(url, "https://t.me/+ym7cdoFQFMMxY2Ux")
        self.assertEqual(title, "Enlace al canal o grupo de Telegram")
        self.assertEqual(platform, "Telegram")

        img_only_payload = {
            "blocks": [
                {
                    "instanceid": 29770,
                    "name": "html",
                    "visible": True,
                    "configs": [
                        {"name": "title", "value": '"Enlace al canal o grupo de Telegram"'},
                        {
                            "name": "text",
                            "value": '"<p><img src=\\"https:\\/\\/www.uneti.edu.ve\\/campus\\/pluginfile.php\\/94648\\/block_html\\/content\\/enlace.gif\\" /></p>"',
                        },
                    ],
                }
            ]
        }
        self.assertEqual(extract_course_channel_info(img_only_payload), ("", "", ""))

    def test_calendar_limitnum_respects_moodle_cap(self):
        recorded_limits = []
        orig_get_cal = self.mock.get_calendar_events

        def spy_get_cal(token: str, timesort_from: int = 0, limitnum: int = 50):
            recorded_limits.append(limitnum)
            return orig_get_cal(token, timesort_from=timesort_from, limitnum=limitnum)

        self.mock.get_calendar_events = spy_get_cal
        token = self.mock.login("estudiante.uneti", "ClaveSegura2026")
        self.service.run_sync(token, now_ts=self.now)
        self.assertEqual(len(recorded_limits), 1)
        self.assertGreaterEqual(recorded_limits[0], 1)
        self.assertLessEqual(recorded_limits[0], 50)

    def test_relative_import_depths_are_valid(self):
        import ast

        app_root = Path(__file__).resolve().parents[1] / "app"
        for py_file in app_root.rglob("*.py"):
            rel_parts = py_file.relative_to(app_root.parent).parts
            # Package depth inside top-level package (e.g. app/ui/main_window.py -> depth 2: app.ui)
            pkg_depth = len(rel_parts) - 1
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level > 0:
                    self.assertLessEqual(
                        node.level,
                        pkg_depth,
                        f"{py_file}: relative import level {node.level} exceeds package depth {pkg_depth}",
                    )

    def test_leader_election_last_used_wins_and_stale_recovery(self):
        db_file = Path(self._tmp.name) / "shared_leader.db"
        repo_a = StorageRepository(db_path=db_file)
        repo_b = StorageRepository(db_path=db_file)

        conn = sqlite3.connect(str(db_file))
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        conn.close()
        self.assertEqual(str(mode).lower(), "wal")

        alive_pids = {1001, 1002}
        leader_a = LeaderCoordinator(
            repo_a, instance_id="inst-a", pid=1001, stale_timeout=30.0, pid_alive_fn=lambda p: p in alive_pids
        )
        leader_b = LeaderCoordinator(
            repo_b, instance_id="inst-b", pid=1002, stale_timeout=30.0, pid_alive_fn=lambda p: p in alive_pids
        )

        leader_a.claim_leadership(now=100.0)
        self.assertTrue(leader_a.is_leader(now=105.0, auto_claim_if_stale=False))
        self.assertFalse(leader_b.is_leader(now=105.0, auto_claim_if_stale=True))

        # Instance B becomes last-used -> claims leadership and demotes A
        leader_b.claim_leadership(now=110.0)
        self.assertTrue(leader_b.is_leader(now=111.0, auto_claim_if_stale=False))
        self.assertFalse(leader_a.is_leader(now=111.0, auto_claim_if_stale=True))

        # If B exits or goes stale, A reclaims cleanly
        alive_pids.discard(1002)
        self.assertTrue(leader_a.is_leader(now=112.0, auto_claim_if_stale=True))

        leader_a.release_leadership()
        self.assertIsNone(repo_a.get_leader())

    def test_sync_service_aborts_when_not_leader(self):
        token = self.mock.login("estudiante.uneti", "ClaveSegura2026")
        api_calls = []
        orig_check = self.mock.check_connectivity

        def spy_check() -> bool:
            api_calls.append("check")
            return orig_check()

        self.mock.check_connectivity = spy_check

        # Non-leader at start: must send zero API calls and zero DB writes
        blocked = self.service.run_sync(token, now_ts=self.now, leader_check=lambda: False)
        self.assertFalse(blocked.success)
        self.assertEqual(api_calls, [])
        self.assertFalse(self.repo.has_snapshot())

        # Leadership lost mid-flight: must abort before persisting snapshots
        checks = iter([True, False])
        mid_abort = self.service.run_sync(
            token,
            now_ts=self.now,
            leader_check=lambda: next(checks, False),
        )
        self.assertFalse(mid_abort.success)
        self.assertEqual(api_calls, ["check"])
        self.assertFalse(self.repo.has_snapshot())

    def test_ui_layout_persistence_isolated_from_preferences(self):
        prefs = AppPreferences(theme="light", developer_mode=True)
        self.repo.save_preferences(prefs)

        layout = {
            "window_geometry": "ZmFrZV9nZW9t",
            "splitters": {"dev_splitter": {"sizes": [400, 600]}},
            "headers": {
                "events_tree": {
                    "widths": [280, 200, 110, 160, 170],
                    "sort_col": 1,
                    "sort_order": 1,
                    "has_user_sort": True,
                }
            },
        }
        self.repo.save_ui_layout(layout)
        self.assertEqual(self.repo.load_ui_layout(), layout)

        # Updating AppPreferences must preserve stored UI layout and vice versa
        prefs.theme = "dark"
        self.repo.save_preferences(prefs)
        self.assertEqual(self.repo.load_preferences(), prefs)
        self.assertEqual(self.repo.load_ui_layout(), layout)

    def test_calendar_cmid_dedup_nested_course_and_html_unescape(self):
        now = 1_797_000_000
        course_lookup = {
            1866: "Proyecto Sociotecnológico III M1 (Infor)-Sección 9B-2026-2",
            1873: "Sistemas operativos (Informática) -Sección 8A-B-2026-2",
            1875: "Gerencia estratégica - PNFII-Sección 8A-B-2026-2",
        }
        assign_payload = {
            "courses": [
                {
                    "id": 1875,
                    "fullname": "Gerencia estratégica - PNFII-Sección 8A-B-2026-2",
                    "assignments": [
                        {
                            "id": 6383,
                            "cmid": 62180,
                            "course": 1875,
                            "name": "Vamos a Consolidar Aprendizajes : Síntesis",
                            "duedate": now + 44 * 3600,
                            "cutoffdate": 0,
                            "allowsubmissionsfromdate": now - 86400,
                            "timemodified": now - 3600,
                            "intro": "",
                        }
                    ],
                }
            ]
        }
        forum_payload = [
            {
                "id": 4860,
                "cmid": 62191,
                "course": 1875,
                "name": "Foro “Los Modelos Estratégicos&#34;",
                "duedate": now + 45 * 86400,
                "cutoffdate": 0,
                "timemodified": now - 3600,
                "intro": "",
            }
        ]
        glossary_payload = {
            "glossaries": [
                {
                    "id": 412,
                    "coursemodule": 62088,
                    "course": 1873,
                    "name": "Curiosidades de los sistemas operativos",
                    "assesstimefinish": 0,
                    "timemodified": now - 3600,
                    "intro": "",
                }
            ]
        }
        course_contents_map = {
            1866: [
                {
                    "id": 1,
                    "modules": [
                        {
                            "id": 61902,
                            "instance": 2087,
                            "modname": "feedback",
                            "name": "POSTULACIÓN PARA PROYECTO SOCIOTECNOLÓGICO",
                            "url": "https://www.uneti.edu.ve/campus/mod/feedback/view.php?id=61902",
                            "dates": [{"label": "Cierra:", "timestamp": now + 45 * 3600}],
                        }
                    ],
                }
            ],
            1873: [
                {
                    "id": 2,
                    "modules": [
                        {
                            "id": 62088,
                            "instance": 412,
                            "modname": "glossary",
                            "name": "Curiosidades de los sistemas operativos",
                            "url": "https://www.uneti.edu.ve/campus/mod/glossary/view.php?id=62088",
                            "dates": [],
                        }
                    ],
                }
            ],
        }
        # Moodle 5 calendar feeds put cmid into ev["instance"], courseid=None, and nested ev["course"]
        cal_events = [
            {
                "id": 23720,
                "name": "Vencimiento de Vamos a Consolidar Aprendizajes : Síntesis",
                "activityname": "Vamos a Consolidar Aprendizajes : Síntesis",
                "modulename": "assign",
                "component": "mod_assign",
                "eventtype": "due",
                "instance": 62180,
                "courseid": None,
                "course": {"id": 1875, "fullname": course_lookup[1875]},
                "timestart": now + 44 * 3600,
                "timesort": now + 44 * 3600,
                "url": "https://www.uneti.edu.ve/campus/mod/assign/view.php?id=62180",
            },
            {
                "id": 23355,
                "name": "POSTULACIÓN PARA PROYECTO SOCIOTECNOLÓGICO cierra",
                "activityname": "POSTULACIÓN PARA PROYECTO SOCIOTECNOLÓGICO",
                "modulename": "feedback",
                "component": "mod_feedback",
                "eventtype": "close",
                "instance": 61902,
                "courseid": None,
                "course": {"id": 1866, "fullname": course_lookup[1866]},
                "timestart": now + 45 * 3600,
                "timesort": now + 45 * 3600,
                "url": "https://www.uneti.edu.ve/campus/mod/feedback/view.php?id=61902",
            },
            {
                "id": 24325,
                "name": "Curiosidades de los sistemas operativos debería ser completado",
                "activityname": "Curiosidades de los sistemas operativos",
                "modulename": "glossary",
                "component": "mod_glossary",
                "eventtype": "expectcompletionon",
                "instance": 62088,
                "courseid": None,
                "course": {"id": 1873, "fullname": course_lookup[1873]},
                "timestart": now + 3 * 86400,
                "timesort": now + 3 * 86400,
                "url": "https://www.uneti.edu.ve/campus/mod/glossary/view.php?id=62088",
            },
            {
                "id": 23871,
                "name": "Foro “Los Modelos Estratégicos&#34; pendiente",
                "activityname": "Foro “Los Modelos Estratégicos&#34;",
                "modulename": "forum",
                "component": "mod_forum",
                "eventtype": "due",
                "instance": 62191,
                "courseid": None,
                "course": {"id": 1875, "fullname": course_lookup[1875]},
                "timestart": now + 45 * 86400,
                "timesort": now + 45 * 86400,
                "url": "https://www.uneti.edu.ve/campus/mod/forum/view.php?id=62191",
            },
            {
                "id": 99999,
                "name": "Mantenimiento Programado Campus",
                "component": "calendar",
                "eventtype": "site",
                "courseid": 0,
                "timestart": now + 10 * 86400,
                "timesort": now + 10 * 86400,
                "url": "",
            },
        ]
        events = SyncService.normalize_events(
            course_lookup=course_lookup,
            assign_payload=assign_payload,
            quiz_payload={},
            calendar_payload={"events": cal_events},
            submission_map={},
            now_ts=now,
            glossary_payload=glossary_payload,
            forum_payload=forum_payload,
            course_contents_map=course_contents_map,
            completion_map={62088: "submitted"},
            upcoming_calendar_payload={"events": cal_events[:3]},
        )
        by_uid = {ev.event_uid: ev for ev in events}
        self.assertEqual(
            set(by_uid.keys()),
            {"assign:6383", "feedback:2087", "glossary:412", "forum:4860", "calendar:99999"},
        )
        self.assertEqual(by_uid["assign:6383"].course_id, 1875)
        self.assertEqual(by_uid["feedback:2087"].course_id, 1866)
        self.assertEqual(by_uid["glossary:412"].course_id, 1873)
        self.assertEqual(by_uid["glossary:412"].course_name, course_lookup[1873])
        self.assertEqual(by_uid["glossary:412"].title, "Curiosidades de los sistemas operativos")
        self.assertEqual(by_uid["glossary:412"].submission_status, "submitted")
        self.assertEqual(by_uid["glossary:412"].status, "submitted")
        self.assertEqual(by_uid["forum:4860"].title, 'Foro “Los Modelos Estratégicos"')
        self.assertEqual(by_uid["calendar:99999"].course_name, "General UNETI")


if __name__ == "__main__":
    unittest.main()
