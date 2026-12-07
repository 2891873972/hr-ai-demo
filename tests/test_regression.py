import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from sqlite3 import connect
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.ai import AIClient
from app.contracts import Role
from app.main import create_app
from app.resume import Page
from app.store import Conflict, Store


ORIGIN = "http://127.0.0.1:8000"
PAGE_TEXT = (
    "姓名：林清禾\n学校：青岚理工学院\n学历：本科\n专业：计算机科学与技术\n"
    "求职方向：后端开发\n到岗时间：一个月内"
)
EXTRACTED = {
    "items": [
        {"key": "name", "value": "林清禾", "page": 1, "quote": "姓名：林清禾"},
        {"key": "school", "value": "青岚理工学院", "page": 1, "quote": "学校：青岚理工学院"},
        {"key": "degree", "value": "本科", "page": 1, "quote": "学历：本科"},
        {"key": "major", "value": "计算机科学与技术", "page": 1, "quote": "专业：计算机科学与技术"},
        {"key": "direction", "value": "后端开发", "page": 1, "quote": "求职方向：后端开发"},
        {"key": "availability", "value": "一个月内", "page": 1, "quote": "到岗时间：一个月内"},
    ]
}
QUESTIONS = {"questions": [{"key": "city", "prompt": "简历里没有意向工作地，请补充。"}]}


def fake_parser(data, mime):
    return [Page(page=1, kind="text", text=PAGE_TEXT, elapsed_ms=5)]


class ScriptedTransport:
    def __call__(self, body):
        system = body["messages"][0]["content"]
        if "摘要" in system:
            facts = json.loads(body["messages"][1]["content"])["facts"]
            content = {
                "clauses": [{"fact_id": fact["id"], "phrasing": "brief"} for fact in facts]
            }
        else:
            content = EXTRACTED if body["max_tokens"] == 2048 else QUESTIONS
        return {
            "choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10},
        }


class InlineExecutor:
    def submit(self, function, *args, **kwargs):
        function(*args, **kwargs)


class Clock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


def confirmed(key, value):
    return {
        "key": key,
        "value": value,
        "state": "confirmed",
        "sources": [{"kind": "answer", "page": None, "quote": value, "value": value}],
    }


class RegressionTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.db_path = Path(temp) / "regression.db"
        self.store = Store(self.db_path)
        self.store.create_job("backend", "后端开发", "hr-1", hr_ids=("hr-2",))

    def make_application(self, candidate_id="candidate-01"):
        return self.store.confirm_application(
            candidate_id,
            uuid4(),
            {
                "job_id": "backend",
                "fields": [confirmed("name", "演示候选人"), confirmed("city", "杭州")],
            },
        )

    def act(self, application, actor_id, role, jobs, action, **payload):
        return self.store.apply_action(
            actor_id,
            role,
            jobs,
            uuid4(),
            application.id,
            {"version": application.version, "action": action, **payload},
        )

    def test_upload_follow_up_and_confirm_flow(self):
        store = Store(Path(tempfile_dir := self.enterContext(TemporaryDirectory())) / "intake.db")
        store.create_job("backend", "后端开发", "hr-1")
        ai = AIClient(store, transport=ScriptedTransport())
        passwords = {"candidate-01": "candidate-pass", "hr-1": "hr-pass"}
        app = create_app(
            store, passwords=passwords, ai_client=ai,
            resume_parser=fake_parser, draft_executor=InlineExecutor(),
        )
        client = self.enterContext(TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN}))
        self.assertEqual(
            client.post(
                "/api/session",
                json={"account": "candidate-01", "password": passwords["candidate-01"]},
            ).status_code,
            200,
        )
        draft = client.post(
            "/api/drafts?job_id=backend", content=b"%PDF-fake",
            headers={"Content-Type": "application/pdf"},
        ).json()
        self.assertEqual(draft["step"], "review")
        self.assertEqual([question["key"] for question in draft["questions"]], ["city"])
        self.assertEqual(store.list_applications("candidate-01", Role.CANDIDATE), [])

        patched = client.patch(
            f"/api/drafts/{draft['id']}",
            json={"version": draft["version"], "answers": [{"key": "city", "value": "杭州"}]},
        ).json()
        self.assertEqual(patched["questions"], [])
        application = client.post(
            f"/api/drafts/{draft['id']}/confirm", json={"version": patched["version"]}
        ).json()
        self.assertEqual(application["stage"], "screening")
        self.assertEqual(len(store.get_history(application["id"])), 1)

        detail = store.get_application_detail(
            application["id"], "candidate-01", Role.CANDIDATE
        )
        self.assertEqual(detail["summary_state"], "ready")
        self.assertIn("意向工作地：杭州", detail["summary"])
        self.assertEqual(len(store.platform.messages), 1)
        self.assertEqual(store.platform.messages[0]["body"], detail["summary"])

    def test_concurrent_screening_only_once(self):
        application = self.make_application()
        barrier = Barrier(2, timeout=5)

        def run(actor_id, action, **payload):
            barrier.wait()
            try:
                return self.act(application, actor_id, Role.HR, (), action, **payload)
            except Conflict as error:
                return error

        with ThreadPoolExecutor(max_workers=2) as workers:
            invite = workers.submit(run, "hr-1", "invite")
            close = workers.submit(run, "hr-2", "close", note="结束")
            results = [invite.result(timeout=15), close.result(timeout=15)]
        self.assertEqual(sum(isinstance(item, Conflict) for item in results), 1)
        winner = next(item for item in results if not isinstance(item, Conflict))
        self.assertEqual(self.store.get_application(application.id), winner)
        self.assertEqual(len(self.store.get_history(application.id)), 2)

    def test_sync_failure_then_retry_keeps_local_decision(self):
        application = self.make_application()
        self.store.platform.script("tencent", "failed")
        self.store.flush_sync(application.id)
        event = next(
            item
            for item in self.store.get_application_detail(
                application.id, "hr-1", Role.HR
            )["sync"]
            if item["platform"] == "tencent"
        )
        self.assertEqual(event["state"], "failed")
        self.assertEqual(self.store.get_application(application.id).stage.value, "screening")

        self.store.platform.script("tencent", "succeeded")
        retried = self.store.retry_sync("hr-1", event["id"], application.version)
        self.assertEqual(retried.state, "succeeded")
        self.assertEqual(self.store.get_application(application.id).stage.value, "screening")
        self.assertEqual(len(self.store.platform.ledger_rows()), 1)

    def test_offer_overdue_then_accept_closes_todo(self):
        clock = Clock("2026-12-07T02:00:00+00:00")
        self.enterContext(patch("app.store.utc_now", clock))
        application = self.make_application()
        application = self.act(application, "hr-1", Role.HR, (), "invite")
        application = self.act(application, "hr-1", Role.HR, (), "assessment_pass", note="通过")
        application = self.act(
            application, "interviewer-1", Role.INTERVIEWER, ("backend",),
            "technical_feedback", note="技术通过",
        )
        application = self.act(application, "hr-1", Role.HR, (), "hr_feedback", note="HR 通过")
        application = self.act(application, "hr-1", Role.HR, (), "advance")
        application = self.act(
            application, "manager-1", Role.MANAGER, ("backend",), "final_pass", note="通过"
        )
        application = self.act(
            application, "hr-1", Role.HR, (), "issue",
            deadline="2026-12-07T03:00:00+00:00", note="模拟发出",
        )
        clock.value = "2026-12-07T04:00:00+00:00"
        self.assertEqual(self.store.check_offer_deadlines(), 1)
        with closing(connect(self.db_path)) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT kind FROM todos WHERE application_id = ?", (application.id,)
                ).fetchall(),
                [("offer_overdue",)],
            )

        application = self.act(application, "hr-1", Role.HR, (), "accept")
        self.assertEqual(application.stage.value, "accepted")
        with closing(connect(self.db_path)) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT count(*) FROM todos WHERE application_id = ?", (application.id,)
                ).fetchone()[0],
                0,
            )
        stats = self.store.offer_statistics("hr-1", Role.HR, now=clock.value)
        self.assertEqual(
            (stats[0]["sent"], stats[0]["accepted"], stats[0]["pending"], stats[0]["overdue"], stats[0]["rate"]),
            (1, 1, 0, 0, 1.0),
        )


if __name__ == "__main__":
    unittest.main()
