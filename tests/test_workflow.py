import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import create_app
from app.store import Conflict, Forbidden, Store


ORIGIN = "http://127.0.0.1:8000"
ACCOUNTS = (
    "candidate-01", "candidate-02", "candidate-03", "hr-1", "hr-2",
    "interviewer-1", "manager-1",
)


def confirmed(key, value):
    return {
        "key": key,
        "value": value,
        "state": "confirmed",
        "sources": [{"kind": "answer", "page": None, "quote": value, "value": value}],
    }


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.db_path = Path(temp) / "workflow.db"
        self.store = Store(self.db_path)
        self.store.create_job("backend", "后端开发", "hr-1", hr_ids=("hr-2",))
        self.store.create_job("analyst", "数据分析", "hr-2")
        self.store.create_job("frontend", "前端开发", "hr-1")
        self.passwords = {account: f"pass-{account}" for account in ACCOUNTS}
        self.app = create_app(
            self.store, passwords=self.passwords, ai_client=None
        )

    def login(self, account):
        client = self.enterContext(
            TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        )
        response = client.post(
            "/api/session",
            json={"account": account, "password": self.passwords[account]},
        )
        self.assertEqual(response.status_code, 200)
        return client

    def make_application(self, candidate_id="candidate-01", job_id="backend"):
        return self.store.confirm_application(
            candidate_id,
            uuid4(),
            {
                "job_id": job_id,
                "fields": [
                    confirmed("name", "演示候选人"),
                    confirmed("school", "演示大学"),
                    confirmed("city", "杭州"),
                ],
            },
        )

    def post(self, client, application, **payload):
        return client.post(
            f"/api/applications/{application.id}/actions",
            json={"version": application.version, **payload},
            headers={"Idempotency-Key": str(uuid4())},
        )

    def act(self, client, application, **payload):
        response = self.post(client, application, **payload)
        self.assertEqual(response.status_code, 200, response.text)
        return self.store.get_application(application.id)

    def reach_first_interview(self, candidate_id="candidate-01", job_id="backend"):
        application = self.make_application(candidate_id, job_id)
        hr = self.login("hr-1") if job_id != "analyst" else self.login("hr-2")
        application = self.act(hr, application, action="invite")
        self.assertEqual(application.stage.value, "assessment")
        application = self.act(hr, application, action="assessment_pass", note="测评通过")
        self.assertEqual(application.stage.value, "first_interview")
        return application

    def reach_final_interview(self, candidate_id="candidate-01", job_id="backend"):
        application = self.reach_first_interview(candidate_id, job_id)
        if job_id == "analyst":
            hr = self.login("hr-2")
        else:
            hr = self.login("hr-1")
        interviewer = self.login("interviewer-1")
        application = self.act(
            interviewer, application, action="technical_feedback", note="技术面通过"
        )
        application = self.act(hr, application, action="hr_feedback", note="HR 面通过")
        application = self.act(hr, application, action="advance")
        self.assertEqual(application.stage.value, "final_interview")
        return application

    def counts(self, table):
        with closing(sqlite3.connect(self.db_path)) as conn:
            return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def test_full_flow_is_audited_and_never_calls_the_model(self):
        application = self.make_application()
        hr = self.login("hr-1")
        interviewer = self.login("interviewer-1")
        manager = self.login("manager-1")

        application = self.act(hr, application, action="invite")
        self.assertEqual(application.stage.value, "assessment")
        self.assertEqual(application.next_action, "等待测评结果")
        application = self.act(hr, application, action="assessment_pass", note="测评通过")
        self.assertEqual(application.stage.value, "first_interview")
        application = self.act(
            interviewer, application, action="technical_feedback", note="技术面通过"
        )
        self.assertEqual(application.stage.value, "first_interview")
        application = self.act(hr, application, action="hr_feedback", note="HR 面通过")
        application = self.act(hr, application, action="advance")
        self.assertEqual(application.stage.value, "final_interview")
        self.assertEqual(application.next_action, "等待主管终面")
        application = self.act(manager, application, action="final_pass", note="主管通过")
        self.assertEqual(application.stage.value, "negotiation")

        history = self.store.get_history(application.id)
        self.assertEqual(
            [item.action for item in history],
            [
                "confirm", "invite", "assessment_pass", "technical_feedback",
                "hr_feedback", "advance", "final_pass",
            ],
        )
        self.assertEqual(
            [item.role.value for item in history],
            ["candidate", "hr", "hr", "interviewer", "hr", "hr", "manager"],
        )
        self.assertEqual(
            [item.note for item in history if item.action.endswith("feedback")],
            ["技术面通过", "HR 面通过"],
        )
        self.assertEqual(self.counts("ai_calls"), 0)
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(
                conn.execute("SELECT kind, owner_id FROM todos").fetchall(),
                [("negotiation", "hr-1")],
            )

    def test_request_info_and_close_are_audited_for_hr(self):
        application = self.make_application()
        hr = self.login("hr-1")
        application = self.act(
            hr, application, action="request_info", keys=["school"], note="请核对学校"
        )
        self.assertEqual(application.stage.value, "supplement")
        history = self.store.get_history(application.id)
        self.assertEqual(history[-1].action, "request_info")
        self.assertEqual(history[-1].note, "请核对学校")
        with closing(sqlite3.connect(self.db_path)) as conn:
            requested = conn.execute(
                "SELECT requested_keys_json FROM application_history ORDER BY version DESC LIMIT 1"
            ).fetchone()[0]
            self.assertEqual(requested, '["school"]')

        closing_app = self.make_application("candidate-02", "frontend")
        closed = self.act(hr, closing_app, action="close", note="岗位不匹配")
        self.assertEqual(closed.stage.value, "closed")
        history = self.store.get_history(closing_app.id)
        self.assertEqual(history[-1].action, "close")
        self.assertEqual(history[-1].role.value, "hr")
        with closing(sqlite3.connect(self.db_path)) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM todos WHERE application_id = ?", (closing_app.id,)
                ).fetchone()[0],
                0,
            )

    def test_advance_requires_both_interview_feedbacks(self):
        for candidate_id, first_feedback in (
            ("candidate-01", "technical_feedback"),
            ("candidate-02", "hr_feedback"),
        ):
            with self.subTest(first=first_feedback):
                application = self.reach_first_interview(candidate_id)
                hr = self.login("hr-1")
                interviewer = self.login("interviewer-1")

                blocked = self.post(hr, application, action="advance")
                self.assertEqual(blocked.status_code, 409)
                self.assertEqual(blocked.json()["latest_version"], application.version)

                if first_feedback == "technical_feedback":
                    application = self.act(
                        interviewer, application, action="technical_feedback", note="技术面通过"
                    )
                else:
                    application = self.act(
                        hr, application, action="hr_feedback", note="HR 面通过"
                    )
                blocked = self.post(hr, application, action="advance")
                self.assertEqual(blocked.status_code, 409)
                self.assertEqual(blocked.json()["latest_version"], application.version)

                if first_feedback == "technical_feedback":
                    application = self.act(
                        hr, application, action="hr_feedback", note="HR 面通过"
                    )
                else:
                    application = self.act(
                        interviewer, application, action="technical_feedback", note="技术面通过"
                    )
                application = self.act(hr, application, action="advance")
                self.assertEqual(application.stage.value, "final_interview")

    def test_only_a_manager_can_finish_the_final_interview(self):
        application = self.reach_final_interview("candidate-01")
        hr = self.login("hr-1")
        interviewer = self.login("interviewer-1")
        manager = self.login("manager-1")

        self.assertEqual(
            self.post(hr, application, action="final_pass", note="HR 代填").status_code, 403
        )
        self.assertEqual(
            self.post(interviewer, application, action="final_pass", note="面试官代填").status_code,
            403,
        )
        passed = self.act(manager, application, action="final_pass", note="主管通过")
        self.assertEqual(passed.stage.value, "negotiation")

        closing = self.reach_final_interview("candidate-02")
        self.assertEqual(
            self.post(hr, closing, action="close", note="HR 结束").status_code, 403
        )
        self.assertEqual(
            self.post(manager, closing, action="close", note="主管结束").status_code, 200
        )
        self.assertEqual(self.store.get_application(closing.id).stage.value, "closed")

        unassigned = self.make_application("candidate-03", "frontend")
        self.assertEqual(
            self.post(manager, unassigned, action="invite").status_code, 403
        )
        self.assertEqual(self.store.get_application(unassigned.id).stage.value, "screening")

    def test_roles_and_stages_are_enforced(self):
        application = self.make_application()
        candidate = self.login("candidate-01")
        interviewer = self.login("interviewer-1")
        hr = self.login("hr-1")

        self.assertEqual(self.post(candidate, application, action="invite").status_code, 403)
        self.assertEqual(
            self.post(interviewer, application, action="invite").status_code, 403
        )
        application = self.act(hr, application, action="invite")
        self.assertEqual(
            self.post(hr, application, action="invite").status_code, 409
        )
        self.assertEqual(
            self.post(interviewer, application, action="technical_feedback", note="越阶段").status_code,
            409,
        )
        application = self.act(hr, application, action="assessment_pass", note="测评通过")
        self.assertEqual(
            self.post(hr, application, action="technical_feedback", note="HR 代填").status_code,
            403,
        )
        feedback = self.act(
            interviewer, application, action="technical_feedback", note="技术面通过"
        )
        self.assertEqual(feedback.stage.value, "first_interview")

    def test_concurrent_screening_writes_only_apply_once(self):
        application = self.make_application()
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
        winner = next(result for result in results if not isinstance(result, Conflict))
        self.assertEqual(conflicts[0].latest_version, application.version + 1)
        self.assertEqual(self.store.get_application(application.id), winner)
        self.assertEqual(len(self.store.get_history(application.id)), 2)
        self.assertEqual(self.counts("ai_calls"), 0)
        self.assertEqual(self.counts("write_receipts"), 2)

    def test_hr_actions_require_a_current_grant(self):
        application = self.make_application()
        with self.store.transaction() as conn:
            conn.execute(
                "DELETE FROM job_hr_access WHERE job_id = 'backend' AND user_id = 'hr-1'"
            )
        hr = self.login("hr-1")
        self.assertEqual(self.post(hr, application, action="invite").status_code, 403)
        with self.assertRaises(Forbidden):
            self.store.apply_screening_action(
                "hr-1", uuid4(), application.id,
                {"version": application.version, "action": "invite"},
            )


if __name__ == "__main__":
    unittest.main()
