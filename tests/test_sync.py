import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from app.contracts import Role
from app.main import create_app
from app.store import Conflict, Store


ORIGIN = "http://127.0.0.1:8000"
ACCOUNTS = ("hr-1", "hr-2", "interviewer-1")


def confirmed(key, value):
    return {
        "key": key,
        "value": value,
        "state": "confirmed",
        "sources": [{"kind": "answer", "page": None, "quote": value, "value": value}],
    }


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.db_path = Path(temp) / "sync.db"
        self.store = Store(self.db_path)
        self.store.create_job("backend", "后端开发", "hr-1", hr_ids=("hr-2",))
        self.store.create_job("analyst", "数据分析", "hr-2")
        self.store.create_job("frontend", "前端开发", "hr-1")
        self.passwords = {account: f"pass-{account}" for account in ACCOUNTS}
        self.app = create_app(self.store, passwords=self.passwords, ai_client=None)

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

    def act(self, application, action, **payload):
        return self.store.apply_action(
            "hr-1",
            Role.HR,
            (),
            uuid4(),
            application.id,
            {"version": application.version, "action": action, **payload},
        )

    def sync_events(self, application_id):
        return self.store.get_application_detail(
            application_id, "hr-1", Role.HR
        )["sync"]

    def test_wecom_push_is_simulated_and_stale_versions_stop(self):
        application = self.make_application()
        queued = self.store.queue_wecom(application.id)
        self.assertEqual(queued.platform, "wecom")
        self.assertEqual(queued.mode, "simulation")
        self.assertEqual(queued.state, "pending")
        self.store.flush_sync(application.id)
        self.assertEqual(self.store.get_sync_event(queued.id).state, "succeeded")

        view = self.store.simulation_view("hr-1", Role.HR)
        self.assertEqual(len(view.messages), 1)
        body = view.messages[0].body
        self.assertIn("应聘岗位：后端开发", body)
        self.assertIn("学校：演示大学", body)
        self.assertNotIn("演示候选人", body)
        self.assertEqual(self.store.platform.calls, {"wecom": 1, "tencent": 1})

        stale = self.make_application("candidate-02")
        old_push = self.store.queue_wecom(stale.id)
        stale = self.act(stale, "invite")
        self.assertEqual(self.store.get_sync_event(old_push.id).state, "superseded")
        self.store.flush_sync(stale.id)
        self.assertEqual(self.store.platform.calls["wecom"], 1)
        self.assertEqual(len(self.store.simulation_view("hr-1", Role.HR).messages), 1)

    def test_tencent_add_then_update_keeps_one_row_and_remark(self):
        application = self.make_application()
        self.store.flush_sync(application.id)
        rows = self.store.platform.ledger_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["stage"], rows[0]["version"]), ("screening", 0))

        edited = self.store.update_simulation_remark(
            "hr-1", application.id, rows[0]["version"], "重点候选人"
        )
        self.assertEqual(edited.remark, "重点候选人")
        self.assertEqual(self.store.platform.calls["tencent"], 1)

        application = self.act(application, "invite")
        self.store.flush_sync(application.id)
        rows = self.store.platform.ledger_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["stage"], rows[0]["version"]), ("assessment", 1))
        self.assertEqual(rows[0]["remark"], "重点候选人")
        self.assertEqual(self.store.platform.calls["tencent"], 2)
        with self.assertRaises(Conflict):
            self.store.update_simulation_remark("hr-1", application.id, 0, "旧版本")

    def test_unknown_receipt_is_not_resent_and_failed_events_can_retry(self):
        application = self.make_application()
        self.store.platform.script("tencent", "unknown")
        self.store.flush_sync(application.id)
        event = next(
            item for item in self.sync_events(application.id) if item["platform"] == "tencent"
        )
        self.assertEqual(event["state"], "unknown")
        calls = self.store.platform.calls["tencent"]
        self.store.flush_sync(application.id)
        self.assertEqual(self.store.platform.calls["tencent"], calls)
        self.assertEqual(self.store.platform.ledger_rows(), [])
        with self.assertRaises(Conflict):
            self.store.retry_sync("hr-1", event["id"], application.version)

        failed = self.make_application("candidate-02")
        self.store.platform.script("tencent", "failed")
        self.store.flush_sync(failed.id)
        event = next(
            item for item in self.sync_events(failed.id) if item["platform"] == "tencent"
        )
        self.assertEqual(event["state"], "failed")
        self.assertEqual(self.store.get_application(failed.id).stage.value, "screening")
        self.assertEqual(self.store.get_history(failed.id)[-1].action, "confirm")

        failed = self.act(failed, "invite")
        self.assertEqual(self.store.get_sync_event(event["id"]).state, "superseded")
        with self.assertRaises(Conflict):
            self.store.retry_sync("hr-1", event["id"], 0)

        retry = self.make_application("candidate-03")
        self.store.platform.script("tencent", "failed")
        self.store.flush_sync(retry.id)
        failed_event = next(
            item for item in self.sync_events(retry.id) if item["platform"] == "tencent"
        )
        self.assertEqual(self.store.get_application(retry.id).stage.value, "screening")
        self.store.platform.script("tencent", "succeeded")
        view = self.store.retry_sync("hr-1", failed_event["id"], retry.version)
        self.assertEqual(view.state, "succeeded")
        self.assertEqual(self.store.get_application(retry.id).stage.value, "screening")
        self.assertEqual(len(self.store.platform.ledger_rows()), 1)

    def test_simulation_and_retry_endpoints_enforce_roles_and_versions(self):
        application = self.make_application()
        self.store.flush_sync(application.id)
        application = self.act(application, "invite")
        self.store.flush_sync(application.id)

        hr = self.login("hr-1")
        view = hr.get("/api/simulation")
        self.assertEqual(view.status_code, 200)
        self.assertEqual(len(view.json()["rows"]), 1)
        row = view.json()["rows"][0]
        self.assertEqual((row["application_id"], row["version"]), (application.id, 1))

        edited = hr.patch(
            f"/api/simulation/rows/{application.id}",
            json={"version": 1, "remark": "重点候选人"},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["remark"], "重点候选人")
        self.assertEqual(
            hr.patch(
                f"/api/simulation/rows/{application.id}",
                json={"version": 0, "remark": "旧版本"},
            ).status_code,
            409,
        )

        interviewer = self.login("interviewer-1")
        self.assertEqual(interviewer.get("/api/simulation").status_code, 403)
        self.assertEqual(
            interviewer.patch(
                f"/api/simulation/rows/{application.id}",
                json={"version": 1, "remark": "越权"},
            ).status_code,
            403,
        )

        analyst = self.make_application("candidate-02", "analyst")
        self.store.flush_sync(analyst.id)
        visible = hr.get("/api/simulation").json()
        self.assertNotIn(analyst.id, {row["application_id"] for row in visible["rows"]})

    def test_failed_delivery_does_not_undo_the_api_decision_and_retry_recovers(self):
        application = self.make_application()
        hr = self.login("hr-1")
        self.store.platform.script("tencent", "failed")
        response = hr.post(
            f"/api/applications/{application.id}/actions",
            json={"version": application.version, "action": "invite"},
            headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["stage"], "assessment")
        current = response.json()["version"]
        failed = next(
            item
            for item in self.sync_events(application.id)
            if item["platform"] == "tencent" and item["state"] == "failed"
        )
        self.store.platform.script("tencent", "succeeded")

        retry = hr.post(f"/api/sync/{failed['id']}/retry", json={"version": current})
        self.assertEqual(retry.status_code, 202, retry.text)
        self.assertEqual(retry.json()["state"], "succeeded")
        self.assertEqual(self.store.get_application(application.id).stage.value, "assessment")
        self.assertEqual(len(self.store.platform.ledger_rows()), 1)
        self.assertEqual(self.store.ledger_mode, "simulation")


if __name__ == "__main__":
    unittest.main()
