import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from fastapi.testclient import TestClient

from app.contracts import Role
from app.main import create_app
from app.store import Store


ORIGIN = "http://127.0.0.1:8000"
ACCOUNTS = ("hr-1", "interviewer-1", "manager-1")
ROLES = {
    "hr-1": (Role.HR, ()),
    "interviewer-1": (Role.INTERVIEWER, ("backend",)),
    "manager-1": (Role.MANAGER, ("backend",)),
}


def confirmed(key, value):
    return {
        "key": key,
        "value": value,
        "state": "confirmed",
        "sources": [{"kind": "answer", "page": None, "quote": value, "value": value}],
    }


class DashboardTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.db_path = Path(temp) / "dashboard.db"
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

    def make_application(self, candidate_id, job_id="backend"):
        return self.store.confirm_application(
            candidate_id,
            uuid4(),
            {
                "job_id": job_id,
                "fields": [confirmed("name", "演示候选人"), confirmed("city", "杭州")],
            },
        )

    def act(self, application, actor_id, action, **payload):
        role, jobs = ROLES[actor_id]
        return self.store.apply_action(
            actor_id,
            role,
            jobs,
            uuid4(),
            application.id,
            {"version": application.version, "action": action, **payload},
        )

    def reach_negotiation(self, candidate_id):
        application = self.make_application(candidate_id)
        application = self.act(application, "hr-1", "invite")
        application = self.act(application, "hr-1", "assessment_pass", note="测评通过")
        application = self.act(
            application, "interviewer-1", "technical_feedback", note="技术面通过"
        )
        application = self.act(application, "hr-1", "hr_feedback", note="HR 面通过")
        application = self.act(application, "hr-1", "advance")
        application = self.act(application, "manager-1", "final_pass", note="主管通过")
        self.assertEqual(application.stage.value, "negotiation")
        return application

    def test_dashboard_reports_stages_todos_offers_and_role_scope(self):
        screening = self.make_application("candidate-01")
        supplement = self.make_application("candidate-02")
        accepted = self.reach_negotiation("candidate-03")
        pending = self.reach_negotiation("candidate-04")

        screening = self.act(screening, "hr-1", "invite")
        supplement = self.act(
            supplement, "hr-1", "request_info", keys=["city"], note="请补充城市"
        )
        deadline = "2099-12-31T08:00:00+00:00"
        accepted = self.act(accepted, "hr-1", "issue", deadline=deadline, note="模拟发出")
        accepted = self.act(accepted, "hr-1", "accept")
        pending = self.act(pending, "hr-1", "issue", deadline=deadline, note="模拟发出")

        hr = self.login("hr-1")
        response = hr.get("/api/dashboard")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertTrue(data["simulated"])
        stages = {(item["job_id"], item["stage"]): item["count"] for item in data["stages"]}
        self.assertEqual(stages[("backend", "assessment")], 1)
        self.assertEqual(stages[("backend", "supplement")], 1)
        self.assertEqual(stages[("backend", "accepted")], 1)
        self.assertEqual(stages[("backend", "offer_pending")], 1)
        self.assertNotIn(("backend", "screening"), stages)

        todos = {(item["application_id"], item["kind"]): item["owner_id"] for item in data["todos"]}
        self.assertEqual(todos[(screening.id, "assessment")], "hr-1")
        self.assertEqual(todos[(supplement.id, "supplement")], "candidate-02")

        self.assertEqual(len(data["offers"]), 1)
        offer = data["offers"][0]
        self.assertEqual((offer["sent"], offer["accepted"], offer["declined"], offer["pending"]), (2, 1, 0, 1))
        self.assertEqual(offer["overdue"], 0)
        self.assertEqual(offer["rate"], 0.5)

        revision = data["revision"]
        unchanged = hr.get("/api/dashboard", params={"since": revision})
        self.assertEqual(unchanged.status_code, 204)
        self.assertEqual(unchanged.content, b"")

        frontend = hr.get("/api/dashboard", params={"job_id": "frontend"}).json()
        self.assertEqual(frontend["stages"], [])
        self.assertEqual(frontend["todos"], [])
        self.assertEqual(frontend["offers"], [])
        self.assertEqual(frontend["revision"], revision)
        self.assertEqual(hr.get("/api/dashboard", params={"job_id": "analyst"}).status_code, 403)
        self.assertEqual(hr.get("/api/dashboard", params={"job_id": "missing"}).status_code, 404)

        empty_batch = hr.get("/api/dashboard", params={"batch": "2099-01-01"}).json()
        self.assertEqual(empty_batch["offers"][0]["sent"], 0)
        self.assertIsNone(empty_batch["offers"][0]["rate"])
        filtered = hr.get("/api/dashboard", params={"batch": offer["batch"]}).json()
        self.assertEqual(filtered["offers"][0]["sent"], 2)

        interviewer = self.login("interviewer-1")
        self.assertEqual(interviewer.get("/api/dashboard").status_code, 403)

    def test_five_changes_reach_a_second_window_within_three_seconds(self):
        applications = [
            self.make_application(f"candidate-0{index}") for index in range(1, 6)
        ]
        actor = self.login("hr-1")
        viewer = self.login("hr-1")

        initial = viewer.get("/api/dashboard").json()
        revision = initial["revision"]
        durations = []
        for index, application in enumerate(applications, start=1):
            started = perf_counter()
            response = actor.post(
                f"/api/applications/{application.id}/actions",
                json={"version": application.version, "action": "invite"},
                headers={"Idempotency-Key": str(uuid4())},
            )
            self.assertEqual(response.status_code, 200, response.text)
            snapshot = viewer.get("/api/dashboard", params={"since": revision})
            durations.append(perf_counter() - started)
            self.assertEqual(snapshot.status_code, 200)
            data = snapshot.json()
            self.assertGreater(data["revision"], revision)
            revision = data["revision"]
            stages = {(item["job_id"], item["stage"]): item["count"] for item in data["stages"]}
            self.assertEqual(stages.get(("backend", "assessment")), index)

        self.assertEqual(len(durations), 5)
        self.assertTrue(all(duration < 3 for duration in durations), durations)
        self.assertEqual(viewer.get("/api/dashboard", params={"since": revision}).status_code, 204)

    def test_static_workspace_exposes_dashboard_and_simulation(self):
        client = self.login("hr-1")
        page = client.get("/")
        self.assertEqual(page.status_code, 200)
        for text in ("工作台", "看板", "模拟群与台账", "上传简历"):
            self.assertIn(text, page.text)
        script = client.get("/app.js")
        self.assertEqual(script.status_code, 200)
        for text in ("/api/dashboard", "/api/simulation", "Idempotency-Key", "/api/drafts"):
            self.assertIn(text, script.text)
        self.assertEqual(client.get("/style.css").status_code, 200)


if __name__ == "__main__":
    unittest.main()
