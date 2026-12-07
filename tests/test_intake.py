import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi.testclient import TestClient

from app.ai import AIClient
from app.contracts import FieldKey
from app.main import create_app
from app.resume import Page, ResumeParseError
from app.store import Store


ORIGIN = "http://127.0.0.1:8000"
PAGE_TEXT = (
    "姓名：林清禾\n学校：青岚理工学院\n学历：本科\n专业：计算机科学与技术\n求职方向：后端开发"
)
EXTRACTED = {
    "items": [
        {"key": "name", "value": "林清禾", "page": 1, "quote": "姓名：林清禾"},
        {"key": "school", "value": "青岚理工学院", "page": 1, "quote": "学校：青岚理工学院"},
        {"key": "degree", "value": "本科", "page": 1, "quote": "学历：本科"},
        {"key": "major", "value": "计算机科学与技术", "page": 1, "quote": "专业：计算机科学与技术"},
        {"key": "direction", "value": "后端开发", "page": 1, "quote": "求职方向：后端开发"},
    ]
}
QUESTIONS = {
    "questions": [
        {"key": "city", "prompt": "简历里没有意向工作地，请补充。"},
        {"key": "availability", "prompt": "简历里没有到岗时间，请补充。"},
    ]
}


def fake_parser(data, mime):
    if data == b"broken":
        raise ResumeParseError("invalid_file", 422, "简历损坏")
    return [Page(page=1, kind="text", text=PAGE_TEXT, elapsed_ms=5)]


class ScriptedTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, body):
        self.calls.append(body["max_tokens"])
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


def confirmed(key, value):
    return {
        "key": key,
        "value": value,
        "state": "confirmed",
        "sources": [{"kind": "answer", "page": None, "quote": value, "value": value}],
    }


class IntakeTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.db_path = Path(temp) / "intake.db"
        self.store = Store(self.db_path)
        self.store.create_job("backend", "后端开发", "hr-1")
        self.store.create_job("analyst", "数据分析", "hr-1")
        self.ai = AIClient(self.store, transport=ScriptedTransport())
        self.passwords = {"candidate-01": "candidate-pass", "candidate-02": "other-pass", "hr-1": "hr-pass"}
        self.app = create_app(
            self.store,
            passwords=self.passwords,
            ai_client=self.ai,
            resume_parser=fake_parser,
            draft_executor=InlineExecutor(),
        )
        self.client = self.login("candidate-01")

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

    def upload(self, data=b"%PDF-fake", *, client=None, job_id="backend", mime="application/pdf"):
        return (client or self.client).post(
            f"/api/drafts?job_id={job_id}",
            content=data,
            headers={"Content-Type": mime},
        )

    def counts(self, table):
        with closing(sqlite3.connect(self.db_path)) as conn:
            return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def test_candidate_reviews_confirms_and_repeat_confirm_creates_one_application(self):
        response = self.upload()
        self.assertEqual(response.status_code, 202)
        draft = response.json()
        self.assertEqual(draft["step"], "review")
        self.assertEqual(draft["extraction_origin"], "replay")
        fields = {field["key"]: field for field in draft["fields"]}
        self.assertEqual(fields["name"]["value"], "林清禾")
        self.assertEqual(fields["city"]["state"], "missing")
        self.assertEqual(
            [question["key"] for question in draft["questions"]], ["city", "availability"]
        )
        self.assertEqual(self.counts("applications"), 0)
        self.assertEqual(self.counts("sync_events"), 0)
        self.assertEqual(self.client.get("/api/applications").json(), [])

        patched = self.client.patch(
            f"/api/drafts/{draft['id']}",
            json={"version": draft["version"], "answers": [{"key": "city", "value": "杭州"}]},
        )
        self.assertEqual(patched.status_code, 200)
        patched = patched.json()
        city = {field["key"]: field for field in patched["fields"]}["city"]
        self.assertEqual((city["state"], city["value"]), ("confirmed", "杭州"))
        self.assertEqual(city["sources"][-1]["kind"], "answer")
        self.assertEqual(
            [question["key"] for question in patched["questions"]], ["availability"]
        )

        availability = self.client.patch(
            f"/api/drafts/{draft['id']}",
            json={
                "version": patched["version"],
                "answers": [{"key": "availability", "value": "一个月内"}],
            },
        ).json()
        self.assertEqual(availability["questions"], [])
        fields = {field["key"]: field for field in availability["fields"]}
        self.assertEqual(fields["availability"]["value"], "一个月内")

        confirmed_response = self.client.post(
            f"/api/drafts/{draft['id']}/confirm",
            json={"version": availability["version"]},
        )
        self.assertEqual(confirmed_response.status_code, 200)
        application = confirmed_response.json()
        self.assertEqual(application["stage"], "screening")
        self.assertEqual(self.counts("applications"), 1)
        self.assertEqual(self.counts("sync_events"), 2)

        detail = self.client.get(f"/api/applications/{application['id']}").json()
        self.assertEqual(detail["summary_state"], "ready")
        self.assertEqual(detail["summary_origin"], "replay")
        self.assertIn(f"应聘编号：{application['id']}", detail["summary"])
        self.assertIn("意向工作地：杭州", detail["summary"])
        self.assertNotIn("林清禾", detail["summary"])
        self.assertEqual(self.counts("ai_calls"), 3)

        hr = self.login("hr-1")
        messages = hr.get("/api/simulation").json()["messages"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["body"], detail["summary"])

        repeated = self.client.post(
            f"/api/drafts/{draft['id']}/confirm",
            json={"version": availability["version"]},
        )
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(repeated.json()["id"], application["id"])
        self.assertEqual(self.counts("applications"), 1)
        self.assertEqual(self.counts("ai_calls"), 3)
        self.assertEqual(len(self.client.get("/api/applications").json()), 1)
        self.assertEqual(
            self.client.get(f"/api/drafts/{draft['id']}").json()["step"], "confirmed"
        )

    def test_partial_answers_remove_only_the_answered_question(self):
        draft = self.store.create_draft("candidate-01", "backend")
        self.store.finish_draft(
            draft.id,
            [],
            [
                {"key": "school", "prompt": "请补充学校。", "origin": "replay"},
                {"key": "city", "prompt": "请补充意向工作地。", "origin": "replay"},
            ],
            extraction_origin="replay",
        )

        patched = self.store.update_draft_answers(
            "candidate-01", draft.id, 0, [(FieldKey.CITY, "杭州")]
        )

        self.assertEqual([question.key for question in patched.questions], [FieldKey.SCHOOL])
        fields = {field.key: field for field in patched.fields}
        self.assertEqual(fields[FieldKey.CITY].value, "杭州")

    def test_extraction_failure_allows_manual_intake(self):
        response = self.upload(b"broken")
        self.assertEqual(response.status_code, 202)
        draft = response.json()
        self.assertEqual(draft["step"], "error")
        self.assertEqual(draft["error_code"], "invalid_file")
        self.assertEqual(draft["fields"], [])

        manual = self.client.patch(
            f"/api/drafts/{draft['id']}",
            json={
                "version": draft["version"],
                "answers": [
                    {"key": "name", "value": "林清禾"},
                    {"key": "school", "value": "青岚理工学院"},
                ],
            },
        )
        self.assertEqual(manual.status_code, 200)
        manual = manual.json()
        self.assertEqual(manual["step"], "review")

        result = self.client.post(
            f"/api/drafts/{draft['id']}/confirm", json={"version": manual["version"]}
        )
        self.assertEqual(result.status_code, 200)
        snapshot = self.store.get_snapshot(result.json()["id"])
        self.assertEqual(snapshot["name"].value, "林清禾")
        self.assertEqual(snapshot["city"].state, "withheld")

    def test_confirmation_without_model_skips_summary_and_push(self):
        app = create_app(
            self.store,
            passwords=self.passwords,
            ai_client=None,
            resume_parser=fake_parser,
            draft_executor=InlineExecutor(),
        )
        client = self.enterContext(
            TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        )
        self.assertEqual(
            client.post(
                "/api/session",
                json={"account": "candidate-01", "password": self.passwords["candidate-01"]},
            ).status_code,
            200,
        )
        draft = client.post(
            "/api/drafts?job_id=analyst",
            content=b"broken",
            headers={"Content-Type": "application/pdf"},
        ).json()
        self.assertEqual(draft["step"], "error")

        manual = client.patch(
            f"/api/drafts/{draft['id']}",
            json={
                "version": draft["version"],
                "answers": [
                    {"key": "name", "value": "林清禾"},
                    {"key": "school", "value": "青岚理工学院"},
                ],
            },
        ).json()
        result = client.post(
            f"/api/drafts/{draft['id']}/confirm", json={"version": manual["version"]}
        )
        self.assertEqual(result.status_code, 200)

        detail = client.get(f"/api/applications/{result.json()['id']}").json()
        self.assertEqual(detail["summary_state"], "failed")
        self.assertIsNone(detail["summary"])
        with closing(sqlite3.connect(self.db_path)) as conn:
            platforms = [row[0] for row in conn.execute("SELECT platform FROM sync_events")]
        self.assertEqual(platforms, ["tencent"])

    def test_only_the_owner_can_read_or_change_a_draft(self):
        draft = self.upload().json()
        other = self.login("candidate-02")
        self.assertEqual(other.get(f"/api/drafts/{draft['id']}").status_code, 403)
        self.assertEqual(other.get("/api/applications").json(), [])
        self.assertEqual(
            other.patch(
                f"/api/drafts/{draft['id']}",
                json={"version": draft["version"], "answers": []},
            ).status_code,
            403,
        )
        self.assertEqual(
            other.post(
                f"/api/drafts/{draft['id']}/confirm", json={"version": draft["version"]}
            ).status_code,
            403,
        )

    def test_hr_cannot_upload_and_unknown_job_is_rejected(self):
        hr = self.login("hr-1")
        self.assertEqual(self.upload(client=hr).status_code, 403)
        self.assertEqual(self.upload(job_id="missing").status_code, 404)
        draft = self.upload().json()
        self.assertEqual(hr.get(f"/api/drafts/{draft['id']}").status_code, 403)

    def test_supplement_reuses_the_same_application(self):
        application = self.store.confirm_application(
            "candidate-01",
            uuid4(),
            {
                "job_id": "backend",
                "fields": [
                    confirmed("name", "林清禾"),
                    confirmed("school", "青岚理工学院"),
                    confirmed("city", "杭州"),
                ],
            },
        )
        application = self.store.apply_screening_action(
            "hr-1",
            uuid4(),
            application.id,
            {"version": application.version, "action": "request_info", "keys": ["city"], "note": "请补充"},
        )
        self.assertEqual(application.stage.value, "supplement")

        response = self.client.post(
            f"/api/applications/{application.id}/supplement",
            json={"version": application.version},
        )
        self.assertEqual(response.status_code, 200)
        draft = response.json()
        self.assertEqual(draft["application_id"], application.id)
        self.assertEqual(draft["step"], "review")

        patched = self.client.patch(
            f"/api/drafts/{draft['id']}",
            json={"version": draft["version"], "answers": [{"key": "city", "value": "南京"}]},
        ).json()
        result = self.client.post(
            f"/api/drafts/{draft['id']}/confirm", json={"version": patched["version"]}
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["id"], application.id)
        self.assertEqual(result.json()["stage"], "screening")
        self.assertEqual(self.counts("applications"), 1)
        self.assertEqual(self.store.get_snapshot(application.id)["city"].value, "南京")

    def test_supplement_rejects_wrong_stage_or_version(self):
        application = self.store.confirm_application(
            "candidate-01", uuid4(), {"job_id": "backend", "fields": [confirmed("name", "林清禾")]}
        )
        self.assertEqual(
            self.client.post(
                f"/api/applications/{application.id}/supplement",
                json={"version": application.version},
            ).status_code,
            409,
        )
        hr = self.login("hr-1")
        application = self.store.apply_screening_action(
            "hr-1",
            uuid4(),
            application.id,
            {"version": application.version, "action": "request_info", "keys": ["city"], "note": "请补充"},
        )
        self.assertEqual(
            hr.post(
                f"/api/applications/{application.id}/supplement",
                json={"version": application.version},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/applications/{application.id}/supplement",
                json={"version": application.version + 1},
            ).status_code,
            409,
        )

    def test_static_pages_are_served(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertIn("上传简历", self.client.get("/").text)
        script = self.client.get("/app.js")
        self.assertEqual(script.status_code, 200)
        self.assertIn("/api/drafts", script.text)
        self.assertEqual(self.client.get("/style.css").status_code, 200)


if __name__ == "__main__":
    unittest.main()
