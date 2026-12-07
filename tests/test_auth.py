import json
import unittest
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.main import COOKIE, DEMO_JOBS, PASSWORDS_ENV, SESSION_SECONDS, create_app
from app.store import Store


ORIGIN = "http://127.0.0.1:8000"


class AuthTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.store = Store(Path(temp) / "test.db")
        for job in DEMO_JOBS:
            self.store.create_job(*job)
        self.backend = self.add_application("candidate-01", "backend")
        self.analyst = self.add_application("candidate-02", "analyst")
        self.frontend = self.add_application("candidate-01", "frontend")
        accounts = (
            "candidate-01", "candidate-02", "hr-1", "hr-2", "interviewer-1", "manager-1",
        )
        self.passwords = {account: token_urlsafe(18) for account in accounts}
        self.app = create_app(self.store, passwords=self.passwords)

    def add_application(self, candidate_id, job_id):
        fields = []
        for key, value in (
            ("name", "演示候选人"),
            ("school", "演示大学"),
            ("major", "软件工程"),
            ("city", "杭州"),
        ):
            fields.append({
                "key": key,
                "value": value,
                "state": "confirmed",
                "sources": [{
                    "kind": "text", "page": 1, "quote": f"{value}，演示原文附加内容", "value": value,
                }],
            })
        return self.store.confirm_application(candidate_id, uuid4(), {"job_id": job_id, "fields": fields})

    def client(self, app=None, origin=ORIGIN):
        return self.enterContext(TestClient(
            self.app if app is None else app,
            base_url=origin,
            headers={"Origin": origin},
        ))

    def login(self, client, account):
        return client.post("/api/session", json={"account": account, "password": self.passwords[account]})

    def action(self, client, application, *, key=None, headers=None, payload=None):
        return client.post(
            f"/api/applications/{application.id}/actions",
            json=payload if payload is not None else {"version": application.version, "action": "invite"},
            headers={"Idempotency-Key": str(key or uuid4()), **(headers or {})},
        )

    def test_each_role_can_log_in_with_session_cookie(self):
        for account, role in (
            ("candidate-01", "candidate"),
            ("hr-1", "hr"),
            ("interviewer-1", "interviewer"),
            ("manager-1", "manager"),
        ):
            with self.subTest(role=role):
                client = self.client()
                response = self.login(client, account)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {"user_id": account, "role": role})
                self.assertIn("HttpOnly", response.headers["set-cookie"])
                self.assertIn("SameSite=strict", response.headers["set-cookie"])
                self.assertIn("Path=/api", response.headers["set-cookie"])
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(client.get("/api/jobs").status_code, 200)

    def test_rejects_unauthenticated_and_invalid_credentials_without_echo(self):
        client = self.client()
        for path in ("/api/jobs", "/api/applications", f"/api/applications/{self.backend.id}"):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.json()["code"], "unauthenticated")
        self.assertEqual(self.action(client, self.backend).status_code, 401)
        password = token_urlsafe(18)
        known = client.post("/api/session", json={"account": "hr-1", "password": password})
        unknown = client.post("/api/session", json={"account": "does-not-exist", "password": password})
        invalid = client.post("/api/session", json={
            "account": "hr-1", "password": password, "unexpected": password,
        })
        self.assertEqual(known.status_code, 401)
        self.assertEqual(known.json(), unknown.json())
        self.assertEqual(invalid.status_code, 422)
        self.assertNotIn(password, invalid.text + known.text)

    def test_environment_controls_which_demo_accounts_can_log_in(self):
        configured = json.dumps({"hr-1": self.passwords["hr-1"]})
        with patch.dict("os.environ", {PASSWORDS_ENV: configured}):
            client = self.client(create_app(self.store))
            self.assertEqual(self.login(client, "hr-1").status_code, 200)
            self.assertEqual(self.login(client, "candidate-01").status_code, 401)

    def test_candidate_can_read_only_own_applications(self):
        client = self.client()
        self.assertEqual(self.login(client, "candidate-01").status_code, 200)
        self.assertEqual({job["id"] for job in client.get("/api/jobs").json()}, {
            "analyst", "backend", "frontend",
        })
        applications = client.get("/api/applications").json()
        self.assertEqual({app["id"] for app in applications}, {self.backend.id, self.frontend.id})
        self.assertEqual(client.get("/api/applications?job_id=analyst").json(), [])
        own = client.get(f"/api/applications/{self.backend.id}")
        self.assertEqual(own.status_code, 200)
        self.assertIn("name", {field["key"] for field in own.json()["fields"]})
        denied = client.get(f"/api/applications/{self.analyst.id}")
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("fields", denied.json())

    def test_hr_and_reviewers_are_scoped_to_assigned_jobs(self):
        for account, allowed, denied in (
            ("hr-1", self.backend, self.analyst),
            ("hr-2", self.analyst, self.backend),
            ("interviewer-1", self.backend, self.analyst),
            ("manager-1", self.analyst, self.frontend),
        ):
            with self.subTest(account=account):
                client = self.client()
                self.assertEqual(self.login(client, account).status_code, 200)
                jobs = {job["id"] for job in client.get("/api/jobs").json()}
                self.assertIn(allowed.job_id, jobs)
                self.assertNotIn(denied.job_id, jobs)
                applications = client.get("/api/applications").json()
                self.assertNotIn(denied.id, {app["id"] for app in applications})
                self.assertEqual(
                    client.get("/api/applications", params={"job_id": denied.job_id}).status_code, 403
                )
                self.assertEqual(client.get(f"/api/applications/{denied.id}").status_code, 403)
                response = client.get(f"/api/applications/{allowed.id}")
                self.assertEqual(response.status_code, 200)
                if not account.startswith("hr-"):
                    detail = response.json()
                    self.assertEqual({field["key"] for field in detail["fields"]}, {"school", "major"})
                    self.assertEqual(detail["history"], [])
                    self.assertEqual(detail["sync"], [])
                    self.assertNotIn("演示原文附加内容", response.text)

    def test_only_authorized_hr_can_act_and_repeat_is_idempotent(self):
        client = self.client()
        for account in ("candidate-01", "interviewer-1", "manager-1", "hr-2"):
            with self.subTest(account=account):
                self.assertEqual(self.login(client, account).status_code, 200)
                self.assertEqual(self.action(client, self.backend).status_code, 403)
        self.assertEqual(self.store.get_application(self.backend.id).version, self.backend.version)

        self.assertEqual(self.login(client, "hr-1").status_code, 200)
        forged = self.action(client, self.backend, payload={
            "version": self.backend.version, "action": "invite", "actor_id": "hr-2",
        })
        self.assertEqual(forged.status_code, 422)
        key = uuid4()
        changed = self.action(client, self.backend, key=key)
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(changed.json()["stage"], "assessment")
        self.assertEqual(self.action(client, self.backend, key=key).json(), changed.json())
        conflict = self.action(client, self.backend)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["latest_version"], self.backend.version + 1)
        history = self.store.get_history(self.backend.id)
        self.assertEqual([item.actor_id for item in history], ["candidate-01", "hr-1"])

    def test_hr_scope_uses_current_database_grants(self):
        client = self.client()
        self.assertEqual(self.login(client, "hr-1").status_code, 200)
        self.assertEqual(client.get(f"/api/applications/{self.backend.id}").status_code, 200)
        with self.store.transaction() as conn:
            conn.execute("DELETE FROM job_hr_access WHERE user_id = 'hr-1' AND job_id = 'backend'")
        self.assertEqual(client.get(f"/api/applications/{self.backend.id}").status_code, 403)
        self.assertEqual(self.action(client, self.backend).status_code, 403)

    def test_sign_out_and_account_switch_revoke_old_tokens(self):
        client = self.client()
        independent = self.client()
        self.assertEqual(self.login(client, "hr-1").status_code, 200)
        self.assertEqual(self.login(independent, "hr-1").status_code, 200)
        previous = client.cookies.get(COOKIE)
        self.assertEqual(self.login(client, "candidate-01").status_code, 200)
        new_token = client.cookies.get(COOKIE)
        self.assertNotEqual(previous, new_token)
        replay = self.client()
        replay.cookies.set(COOKIE, previous, path="/api")
        self.assertEqual(replay.get("/api/jobs").status_code, 401)

        response = client.delete("/api/session")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertIsNone(client.cookies.get(COOKIE))
        replay.cookies.set(COOKIE, new_token, path="/api")
        self.assertEqual(replay.get("/api/jobs").status_code, 401)
        self.assertEqual(independent.get("/api/jobs").status_code, 200)

    def test_session_expiry_and_cross_origin_write_checks(self):
        client = self.client()
        credentials = {"account": "hr-1", "password": self.passwords["hr-1"]}
        denied = client.post(
            "/api/session", json=credentials, headers={"Origin": "https://example.invalid"},
        )
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("set-cookie", denied.headers)
        with patch("app.main.monotonic", return_value=100):
            self.assertEqual(self.login(client, "hr-1").status_code, 200)
            self.assertEqual(
                self.action(client, self.backend, headers={"Origin": "https://example.invalid"}).status_code,
                403,
            )
            self.assertEqual(
                client.delete("/api/session", headers={"Origin": "https://example.invalid"}).status_code,
                403,
            )
            self.assertEqual(client.get("/api/jobs").status_code, 200)
        with patch("app.main.monotonic", return_value=100 + SESSION_SECONDS):
            self.assertEqual(client.get("/api/jobs").status_code, 401)

    def test_local_host_is_required(self):
        client = self.client(origin="http://example.invalid")
        self.assertEqual(client.get("/api/jobs").status_code, 400)
