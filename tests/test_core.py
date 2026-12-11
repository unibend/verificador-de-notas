"""Headless self-test suite exercising core models, diffing, mock API, and SQLite storage."""

from __future__ import annotations

import hashlib
import http.server
import json
import os
import shutil
import socketserver
import sqlite3
import struct
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest import mock

from app.core.auth import AuthManager
from app.core.desktop_integration import (
    RunningPackageInfo,
    ensure_linux_desktop_entry,
    get_install_paths,
    get_install_status,
    install_desktop_app,
    set_autostart,
    uninstall_desktop_app,
)
from app.core.leader import LeaderCoordinator
from app.core.logger import SecureFormatter, setup_logging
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
from app.core.updater import (
    UpdateCancelledError,
    check_latest_release,
    download_and_verify_update,
    is_newer_version,
    parse_version,
    select_release_asset,
    verify_binary_payload,
)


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


class TestDesktopIntegrationAndPreferences(unittest.TestCase):
    def test_new_preferences_roundtrip(self):
        repo = StorageRepository(db_path=":memory:")
        prefs = AppPreferences(
            auto_start_enabled=True,
            start_minimized_to_tray=False,
            auto_check_updates=False,
            last_update_check_ts=1_765_000_123,
        )
        repo.save_preferences(prefs)
        loaded = repo.load_preferences()
        self.assertTrue(loaded.auto_start_enabled)
        self.assertFalse(loaded.start_minimized_to_tray)
        self.assertFalse(loaded.auto_check_updates)
        self.assertEqual(loaded.last_update_check_ts, 1_765_000_123)

    def test_linux_install_autostart_update_and_uninstall_preserve_download_and_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            xdg_data = home / ".local" / "share"
            xdg_config = home / ".config"
            app_root = root / "bundle"
            app_root.mkdir(parents=True)
            (app_root / "icon.png").write_bytes(b"PNGDATA")

            downloads = root / "Downloads"
            downloads.mkdir()
            src_appimage = downloads / "VerificadorNotas-4.1.0.AppImage"
            src_appimage.write_bytes(b"\x7fELFappimage-v1")

            pkg = RunningPackageInfo(
                package_kind="appimage",
                is_portable=True,
                source_path=src_appimage,
                system="Linux",
            )
            paths = get_install_paths(
                system="Linux",
                home=home,
                xdg_data_home=xdg_data,
                xdg_config_home=xdg_config,
                package_kind="appimage",
            )

            # Cannot enable autostart before installing
            with self.assertRaises(RuntimeError):
                set_autostart(True, minimized=True, package_info=pkg, paths=paths)

            status = install_desktop_app(app_root, package_info=pkg, paths=paths)
            self.assertTrue(status.is_installed)
            self.assertTrue(src_appimage.exists())
            self.assertTrue(paths.installed_binary.exists())
            self.assertTrue(paths.installed_binary.name.endswith(".AppImage"))
            self.assertEqual(paths.installed_binary.read_bytes(), b"\x7fELFappimage-v1")
            desktop_text = paths.shortcut_path.read_text(encoding="utf-8")
            self.assertIn(str(paths.installed_binary), desktop_text)
            self.assertNotIn("--minimized", desktop_text)

            # Enable autostart minimized -> adds --minimized flag
            st_auto = set_autostart(True, minimized=True, package_info=pkg, paths=paths)
            self.assertTrue(st_auto.autostart_enabled)
            self.assertTrue(st_auto.autostart_minimized)
            auto_text = paths.autostart_path.read_text(encoding="utf-8")
            self.assertIn("--minimized", auto_text)

            # Update autostart to non-minimized
            st_auto_norm = set_autostart(True, minimized=False, package_info=pkg, paths=paths)
            self.assertFalse(st_auto_norm.autostart_minimized)
            self.assertNotIn("--minimized", paths.autostart_path.read_text(encoding="utf-8"))

            # Running a newer portable binary detects needs_install_update=True
            newer_appimage = downloads / "VerificadorNotas-4.2.0.AppImage"
            newer_appimage.write_bytes(b"\x7fELFappimage-v2-newer")
            pkg_v2 = RunningPackageInfo(
                package_kind="appimage",
                is_portable=True,
                source_path=newer_appimage,
                system="Linux",
            )
            st_diff = get_install_status(package_info=pkg_v2, paths=paths)
            self.assertTrue(st_diff.needs_install_update)

            # Simulated DB file in app data should remain untouched by uninstall
            db_marker = root / "verificador.db"
            db_marker.write_text("user-data", encoding="utf-8")

            st_uninstalled = uninstall_desktop_app(package_info=pkg, paths=paths)
            self.assertFalse(st_uninstalled.is_installed)
            self.assertFalse(st_uninstalled.autostart_enabled)
            self.assertFalse(paths.installed_binary.exists())
            self.assertFalse(paths.shortcut_path.exists())
            self.assertFalse(paths.autostart_path.exists())
            self.assertTrue(src_appimage.exists())
            self.assertTrue(db_marker.exists())

    def test_windows_install_paths_and_autostart_shortcuts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lad = root / "LocalAppData"
            ad = root / "RoamingAppData"
            app_root = root / "bundle"
            app_root.mkdir()
            (app_root / "icon.ico").write_bytes(b"ICODATA")
            exe_src = root / "Downloads" / "VerificadorNotas-Windows.exe"
            exe_src.parent.mkdir()
            exe_src.write_bytes(b"MZ" + b"0" * 128)

            pkg = RunningPackageInfo(
                package_kind="exe",
                is_portable=True,
                source_path=exe_src,
                system="Windows",
            )
            paths = get_install_paths(
                system="Windows",
                local_app_data=lad,
                app_data=ad,
                package_kind="exe",
            )
            calls = []

            def _fake_lnk(lnk_path, target_path, arguments="", description="", icon_path=None):
                lnk_path.parent.mkdir(parents=True, exist_ok=True)
                lnk_path.write_text(f"{target_path}|{arguments}", encoding="utf-8")
                calls.append((lnk_path, target_path, arguments))

            with mock.patch("app.core.desktop_integration._create_windows_shortcut", side_effect=_fake_lnk):
                st = install_desktop_app(app_root, package_info=pkg, paths=paths)
                self.assertTrue(st.is_installed)
                self.assertTrue(paths.installed_binary.exists())
                self.assertTrue(exe_src.exists())

                set_autostart(True, minimized=True, package_info=pkg, paths=paths)
                self.assertTrue(paths.autostart_path.exists())
                self.assertIn("--minimized", paths.autostart_path.read_text(encoding="utf-8"))

                uninstall_desktop_app(package_info=pkg, paths=paths)
                self.assertFalse(paths.installed_binary.exists())
                self.assertFalse(paths.autostart_path.exists())


class TestGitHubUpdater(unittest.TestCase):
    def test_version_parsing_and_comparison(self):
        self.assertEqual(parse_version("v4.2.1"), (4, 2, 1))
        self.assertEqual(parse_version("4.10.0-beta1"), (4, 10, 0))
        self.assertTrue(is_newer_version("v4.2.0", "4.1.0"))
        self.assertFalse(is_newer_version("v4.1.0", "4.1.0"))
        self.assertFalse(is_newer_version("v4.0.9", "4.1.0"))

    def test_select_release_asset_by_flavor(self):
        assets = [
            {"name": "VerificadorNotas-Windows-x86_64.exe", "browser_download_url": "https://ex/win.exe", "size": 100},
            {"name": "VerificadorNotas-Linux-x86_64.AppImage", "browser_download_url": "https://ex/app.AppImage", "size": 100},
            {"name": "VerificadorNotas-Linux-x86_64", "browser_download_url": "https://ex/linux_bin", "size": 100},
            {"name": "SHA256SUMS.txt", "browser_download_url": "https://ex/SHA256SUMS.txt", "size": 20},
        ]
        win_asset, win_sum = select_release_asset(assets, "exe", system="Windows")
        self.assertEqual(win_asset.name, "VerificadorNotas-Windows-x86_64.exe")
        self.assertEqual(win_sum.name, "SHA256SUMS.txt")

        appimg, _ = select_release_asset(assets, "appimage", system="Linux")
        self.assertEqual(appimg.name, "VerificadorNotas-Linux-x86_64.AppImage")

        elf, _ = select_release_asset(assets, "linux_bin", system="Linux")
        self.assertEqual(elf.name, "VerificadorNotas-Linux-x86_64")

    def test_verify_binary_payload_magic_and_sha256(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe_path = Path(tmp) / "ok.exe"
            payload = b"MZ" + b"A" * 2048
            exe_path.write_bytes(payload)
            digest = hashlib.sha256(payload).hexdigest()

            verify_binary_payload(exe_path, "exe", expected_sha256=digest, min_bytes=1024)

            with self.assertRaises(ValueError):
                verify_binary_payload(exe_path, "linux_bin", expected_sha256=digest, min_bytes=1024)
            with self.assertRaises(ValueError):
                verify_binary_payload(exe_path, "exe", expected_sha256="0" * 64, min_bytes=1024)

    def test_check_and_download_from_local_release_server(self):
        binary_bytes = b"\x7fELF" + b"Z" * 4096
        digest = hashlib.sha256(binary_bytes).hexdigest()
        sums_bytes = f"{digest}  VerificadorNotas-Linux\n".encode("utf-8")

        class _ReuseTCPServer(socketserver.TCPServer):
            allow_reuse_address = True

        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp) / "updates"

            class _Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, format, *args):
                    return

                def do_GET(self):
                    if self.path == "/releases/latest":
                        body = json.dumps(
                            {
                                "tag_name": "v9.9.9",
                                "html_url": "https://example.invalid/releases/v9.9.9",
                                "body": "Release test",
                                "assets": [
                                    {
                                        "name": "VerificadorNotas-Linux",
                                        "browser_download_url": f"http://127.0.0.1:{port}/bin",
                                        "size": len(binary_bytes),
                                    },
                                    {
                                        "name": "SHA256SUMS.txt",
                                        "browser_download_url": f"http://127.0.0.1:{port}/sums",
                                        "size": len(sums_bytes),
                                    },
                                ],
                            }
                        ).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    elif self.path == "/bin":
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(binary_bytes)))
                        self.end_headers()
                        self.wfile.write(binary_bytes)
                    elif self.path == "/sums":
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(sums_bytes)))
                        self.end_headers()
                        self.wfile.write(sums_bytes)
                    else:
                        self.send_response(404)
                        self.end_headers()

            server = _ReuseTCPServer(("127.0.0.1", 0), _Handler)
            port = server.server_address[1]
            t = threading.Thread(target=server.serve_forever, daemon=True)
            t.start()
            try:
                fake_status = get_install_status(
                    package_info=RunningPackageInfo(
                        package_kind="linux_bin",
                        is_portable=True,
                        source_path=Path(tmp) / "current",
                        system="Linux",
                    )
                )
                with mock.patch("app.core.updater.get_install_status", return_value=fake_status):
                    res = check_latest_release(
                        current_version="4.1.0",
                        api_url=f"http://127.0.0.1:{port}/releases/latest",
                    )
                    self.assertTrue(res.success)
                    self.assertTrue(res.update_available)
                    self.assertTrue(res.can_apply_ota)
                    self.assertEqual(res.latest_version, "9.9.9")

                    staged = download_and_verify_update(res, staging_dir=staging, min_bytes=1024)
                    self.assertTrue(staged.exists())
                    self.assertEqual(staged.read_bytes(), binary_bytes)

                    cancel_ev = threading.Event()
                    cancel_ev.set()
                    with self.assertRaises(UpdateCancelledError):
                        download_and_verify_update(res, staging_dir=staging, cancel_event=cancel_ev, min_bytes=1024)
            finally:
                server.shutdown()
                server.server_close()


class TestCancellableSync(unittest.TestCase):
    def test_cancelled_sync_writes_no_academic_data_or_dumps_but_logs_interruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_dir = os.environ.get("VERIFICADOR_DATA_DIR")
            os.environ["VERIFICADOR_DATA_DIR"] = tmp
            try:
                repo = StorageRepository(db_path=str(Path(tmp) / "test.db"))
                setup_logging(repository=repo)
                client = MockMoodleClient(base_now=1_700_000_000)
                token = client.login("estudiante.uneti", "ClaveSegura2026")
                service = SyncService(repo, client)

                cancel_event = threading.Event()
                orig_get_courses = client.get_enrolled_courses

                def _cancel_midway(*args, **kwargs):
                    cancel_event.set()
                    return orig_get_courses(*args, **kwargs)

                client.get_enrolled_courses = _cancel_midway  # type: ignore[method-assign]
                result = service.run_sync(token, cancel_event=cancel_event)

                self.assertFalse(result.success)
                self.assertTrue(result.cancelled)
                self.assertFalse(repo.has_snapshot())
                self.assertEqual(repo.load_courses(), [])
                self.assertEqual(repo.load_grades(), [])
                self.assertEqual(repo.load_events(), [])
                self.assertEqual(repo.load_changes(), [])
                self.assertEqual(repo.load_raw_dumps(), [])

                logs = repo.load_logs(limit=50)
                self.assertTrue(
                    any("detenida por el usuario" in (entry.get("message") or "").lower() for entry in logs),
                    f"Expected cancellation log entry, got: {logs}",
                )
            finally:
                setup_logging(repository=None, enable_file=False)
                if old_dir is None:
                    os.environ.pop("VERIFICADOR_DATA_DIR", None)
                else:
                    os.environ["VERIFICADOR_DATA_DIR"] = old_dir

    def test_cancelled_resync_preserves_existing_snapshot_untouched(self):
        repo = StorageRepository(db_path=":memory:")
        client = MockMoodleClient(base_now=1_700_000_000)
        token = client.login("estudiante.uneti", "ClaveSegura2026")
        service = SyncService(repo, client)

        first = service.run_sync(token, now_ts=1_700_000_000)
        self.assertTrue(first.success)
        repo.clear_raw_dumps()

        prev_courses = repo.load_courses()
        prev_grades = repo.load_grades()
        prev_events = repo.load_events()

        cancel_event = threading.Event()
        orig_get_assignments = client.get_assignments

        def _cancel_during_assignments(*args, **kwargs):
            cancel_event.set()
            return orig_get_assignments(*args, **kwargs)

        client.get_assignments = _cancel_during_assignments  # type: ignore[method-assign]
        aborted = service.run_sync(token, now_ts=1_700_003_600, cancel_event=cancel_event)

        self.assertFalse(aborted.success)
        self.assertTrue(aborted.cancelled)
        self.assertEqual(repo.load_raw_dumps(), [])
        self.assertEqual([c.course_id for c in repo.load_courses()], [c.course_id for c in prev_courses])
        self.assertEqual(len(repo.load_grades()), len(prev_grades))
        self.assertEqual([e.event_uid for e in repo.load_events()], [e.event_uid for e in prev_events])


if __name__ == "__main__":
    unittest.main()
