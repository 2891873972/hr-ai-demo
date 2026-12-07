import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import uuid4

from pydantic import ValidationError

from app.contracts import Field, FieldKey, Source, Stage
from app.store import Conflict, Forbidden, Store


def confirmed(key, value):
    return {
        "key": key,
        "value": value,
        "state": "confirmed",
        "sources": [{"kind": "answer", "page": None, "quote": value, "value": value}],
    }


class StoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db_path = Path(temp.name) / "store.db"
        self.store = Store(self.db_path)
        self.store.create_job("backend", "后端开发", "hr-1", hr_ids=("hr-2",))
        self.store.create_job("analyst", "数据分析", "hr-3")

    def rows(self, query):
        with closing(sqlite3.connect(self.db_path)) as conn:
            return conn.execute(query).fetchall()

    def apply(self, candidate_id="candidate-1", job_id="backend", *fields):
        return self.store.confirm_application(
            candidate_id,
            uuid4(),
            {"job_id": job_id, "fields": [confirmed("name", "测试候选人"), *fields]},
        )

    def test_same_candidate_two_jobs_reuse_profile_and_keep_separate_applications(self):
        first = self.apply(
            "candidate-1", "backend", confirmed("school", "测试大学"), confirmed("city", "杭州")
        )
        second = self.store.confirm_application(
            "candidate-1",
            uuid4(),
            {"job_id": "analyst", "fields": [confirmed("city", "南京")]},
        )

        self.assertNotEqual(first.id, second.id)
        self.assertEqual(self.rows("SELECT count(*) FROM candidate_profiles"), [(1,)])
        self.assertEqual(self.rows("SELECT count(*) FROM applications"), [(2,)])
        self.assertEqual(self.store.get_snapshot(first.id)[FieldKey.CITY].value, "杭州")
        second_fields = self.store.get_snapshot(second.id)
        self.assertEqual(second_fields[FieldKey.CITY].value, "南京")
        self.assertEqual(second_fields[FieldKey.SCHOOL].value, "测试大学")

        self.store.apply_screening_action(
            "hr-1", uuid4(), first.id, {"version": first.version, "action": "invite"}
        )
        self.assertEqual(self.store.get_application(first.id).stage, Stage.ASSESSMENT)
        self.assertEqual(self.store.get_application(second.id), second)

    def test_people_with_same_name_are_kept_separate(self):
        a = self.apply("candidate-1")
        b = self.apply("candidate-2")
        self.assertNotEqual(a.id, b.id)
        self.assertEqual(self.rows("SELECT count(*) FROM candidate_profiles"), [(2,)])
        self.assertEqual(self.rows("SELECT count(*) FROM applications"), [(2,)])

    def test_retry_returns_original_response_after_restart_and_later_mutation(self):
        key = uuid4()
        payload = {"job_id": "backend", "fields": [confirmed("name", "测试候选人")]}
        original = self.store.confirm_application("candidate-1", key, payload)
        action = {"version": original.version, "action": "invite"}
        action_key = uuid4()
        changed = self.store.apply_screening_action("hr-1", action_key, original.id, action)

        reopened = Store(self.db_path)
        self.assertEqual(reopened.confirm_application("candidate-1", key, payload), original)
        self.assertEqual(
            reopened.apply_screening_action("hr-1", action_key, original.id, action), changed
        )
        self.assertEqual(reopened.get_application(original.id), changed)
        with self.assertRaises(Conflict) as reuse:
            reopened.confirm_application("candidate-1", key, {**payload, "job_id": "analyst"})
        self.assertEqual(reuse.exception.latest_version, changed.version)
        with self.assertRaises(Conflict):
            reopened.confirm_application("candidate-1", uuid4(), payload)

        # The same request ID belongs to a different receipt for a different user.
        other = reopened.confirm_application("candidate-2", key, payload)
        self.assertNotEqual(other.id, original.id)
        self.assertEqual(self.rows("SELECT revision FROM dashboard_state"), [(3,)])

    def test_only_one_concurrent_screening_write_succeeds(self):
        application = self.apply()
        barrier = Barrier(2, timeout=5)

        def run(actor_id, action):
            barrier.wait()
            try:
                return self.store.apply_screening_action(
                    actor_id, uuid4(), application.id, {"version": application.version, **action}
                )
            except Conflict as exc:
                return exc

        with ThreadPoolExecutor(max_workers=2) as workers:
            invite = workers.submit(run, "hr-1", {"action": "invite"})
            close = workers.submit(run, "hr-2", {"action": "close", "note": "流程结束"})
            results = [invite.result(timeout=15), close.result(timeout=15)]

        conflicts = [result for result in results if isinstance(result, Conflict)]
        self.assertEqual(len(conflicts), 1)
        (winner,) = [result for result in results if not isinstance(result, Conflict)]
        self.assertEqual(conflicts[0].latest_version, application.version + 1)
        self.assertEqual(self.store.get_application(application.id), winner)
        self.assertEqual(len(self.store.get_history(application.id)), 2)
        self.assertEqual(self.rows("SELECT revision FROM dashboard_state"), [(2,)])
        self.assertEqual(
            self.rows("SELECT version, mode, state FROM sync_events ORDER BY version"),
            [(0, "simulation", "superseded"), (1, "simulation", "pending")],
        )
        self.assertEqual(self.rows("SELECT count(*) FROM write_receipts"), [(2,)])

    def test_supplement_keeps_application_id_and_old_snapshot(self):
        first = self.apply(
            "candidate-1", "backend", confirmed("major", "软件工程"), confirmed("city", "杭州")
        )
        old = self.store.get_snapshot(first.id)
        review = self.store.apply_screening_action(
            "hr-1", uuid4(), first.id,
            {"version": first.version, "action": "request_info", "keys": ["major"], "note": "核对专业"},
        )
        self.assertEqual(self.rows("SELECT kind, owner_id FROM todos"), [("supplement", "candidate-1")])
        self.assertEqual(self.store.get_snapshot(first.id, review.version), old)

        fields = [confirmed("major", "计算机科学与技术")]
        payload = {"job_id": first.job_id, "application_id": first.id, "fields": fields}
        with self.assertRaises(Conflict):
            self.store.confirm_application(
                "candidate-1", uuid4(), {**payload, "version": first.version}
            )
        with self.assertRaises(Forbidden):
            self.store.confirm_application(
                "candidate-2", uuid4(), {**payload, "version": review.version}
            )
        updated = self.store.confirm_application(
            "candidate-1", uuid4(), {**payload, "version": review.version}
        )
        self.assertEqual(updated.id, first.id)
        self.assertEqual(updated.stage, Stage.SCREENING)
        self.assertEqual(self.store.get_snapshot(first.id, first.version), old)
        latest = self.store.get_snapshot(first.id)
        self.assertEqual(latest[FieldKey.MAJOR].value, "计算机科学与技术")
        self.assertEqual(latest[FieldKey.CITY].value, "杭州")
        self.assertEqual(self.rows("SELECT kind, owner_id FROM todos"), [("screening", "hr-1")])
        history = self.store.get_history(first.id)
        self.assertEqual([item.action for item in history], ["confirm", "request_info", "confirm"])
        self.assertTrue(all(item.at.utcoffset() == timedelta(0) for item in history))

    def test_cross_job_action_cannot_write_even_with_a_valid_application_version(self):
        application = self.apply()
        with self.assertRaises(Forbidden):
            self.store.apply_screening_action(
                "hr-3", uuid4(), application.id, {"version": application.version, "action": "invite"}
            )
        self.assertEqual(self.store.get_application(application.id), application)
        self.assertEqual(self.rows("SELECT revision FROM dashboard_state"), [(1,)])

    def test_permission_revocation_applies_to_retried_actions(self):
        application = self.apply()
        key = uuid4()
        action = {"version": application.version, "action": "invite"}
        changed = self.store.apply_screening_action("hr-2", key, application.id, action)
        with self.store.transaction() as conn:
            conn.execute("DELETE FROM job_hr_access WHERE job_id = 'backend' AND user_id = 'hr-2'")

        with self.assertRaises(Forbidden):
            self.store.apply_screening_action("hr-2", key, application.id, action)
        self.assertEqual(self.store.get_application(application.id), changed)
        self.assertEqual(self.rows("SELECT revision FROM dashboard_state"), [(2,)])

    def test_failure_at_last_insert_rolls_back_every_side_effect(self):
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("""CREATE TRIGGER abort_receipt BEFORE INSERT ON write_receipts
                            BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        key = uuid4()
        payload = {"job_id": "backend", "fields": [confirmed("name", "测试候选人")]}
        with self.assertRaisesRegex(sqlite3.IntegrityError, "test failure"):
            self.store.confirm_application("candidate-1", key, payload)

        for table in (
            "candidate_profiles", "applications", "application_snapshots", "application_history",
            "todos", "sync_events", "write_receipts",
        ):
            with self.subTest(table=table):
                self.assertEqual(self.rows(f"SELECT count(*) FROM {table}"), [(0,)])
        self.assertEqual(self.rows("SELECT revision FROM dashboard_state"), [(0,)])

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.execute("DROP TRIGGER abort_receipt")
        app = self.store.confirm_application("candidate-1", key, payload)
        self.assertEqual(app.stage, Stage.SCREENING)
        self.assertEqual(self.rows("SELECT revision FROM dashboard_state"), [(1,)])
        self.assertEqual(self.rows("PRAGMA foreign_key_check"), [])

        with self.store.transaction() as conn:
            conn.execute("""CREATE TRIGGER abort_receipt BEFORE INSERT ON write_receipts
                            BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "test failure"):
            self.store.apply_screening_action(
                "hr-1", uuid4(), app.id, {"version": app.version, "action": "invite"}
            )
        self.assertEqual(self.store.get_application(app.id), app)
        self.assertEqual(len(self.store.get_history(app.id)), 1)
        self.assertEqual(self.rows("SELECT kind FROM todos"), [("screening",)])
        self.assertEqual(self.rows("SELECT state FROM sync_events"), [("pending",)])
        self.assertEqual(self.rows("SELECT revision FROM dashboard_state"), [(1,)])

    def test_rejects_unconfirmed_missing_name_unknown_fields_and_wrong_source_page(self):
        for entry, expected in (
            ({"job_id": "backend", "fields": [], "stage": "accepted"}, ValidationError),
            ({"job_id": "backend", "fields": []}, ValueError),
            (
                {"job_id": "backend", "fields": [
                    {"key": "city", "value": None, "state": "conflict", "sources": []},
                ]},
                ValidationError,
            ),
        ):
            with self.assertRaises(expected):
                self.store.confirm_application("candidate-1", uuid4(), entry)

        with self.assertRaises(ValidationError):
            Source(kind="ocr", page=None, quote="测试城市", value="测试城市")
        with self.assertRaises(ValidationError):
            Field(key="name", value="测试候选人", state="confirmed", sources=[])
        self.assertEqual(self.rows("SELECT revision FROM dashboard_state"), [(0,)])
