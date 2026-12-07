import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.contracts import Role
from app.main import create_app
from app.store import InvalidDeadline, Store
from app.workflow import summarize_offers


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


class Clock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class OfferTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.db_path = Path(temp) / "offer.db"
        self.clock = Clock("2026-12-07T02:00:00+00:00")
        self.enterContext(patch("app.store.utc_now", self.clock))
        self.store = Store(self.db_path)
        self.store.create_job("backend", "后端开发", "hr-1", hr_ids=("hr-2",))
        self.passwords = {account: f"pass-{account}" for account in ACCOUNTS}
        self.app = create_app(self.store, passwords=self.passwords, ai_client=None)

    def make_application(self, candidate_id):
        return self.store.confirm_application(
            candidate_id,
            uuid4(),
            {
                "job_id": "backend",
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

    def rows(self, query, params=()):
        with closing(sqlite3.connect(self.db_path)) as conn:
            return conn.execute(query, params).fetchall()

    def test_four_offers_share_a_batch_with_one_overdue_todo(self):
        offers = {
            candidate: self.reach_negotiation(candidate)
            for candidate in ("candidate-01", "candidate-02", "candidate-03", "candidate-04")
        }
        for candidate, application in offers.items():
            deadline = (
                "2026-12-07T03:00:00+00:00"
                if candidate == "candidate-04"
                else "2026-12-09T02:00:00+00:00"
            )
            offered = self.act(
                application, "hr-1", "issue", deadline=deadline, note="模拟发出 Offer"
            )
            self.assertEqual(offered.stage.value, "offer_pending")
            self.assertEqual(offered.offer.batch, "2026-12-07")
            self.assertEqual(offered.offer.status, "pending")
            self.assertTrue(offered.offer.simulated)
            self.assertIsNone(offered.offer.answered_at)
            offers[candidate] = offered

        accepted = self.act(offers["candidate-01"], "hr-1", "accept")
        self.assertEqual(accepted.stage.value, "accepted")
        self.assertEqual(accepted.offer.status, "accepted")
        self.assertIsNotNone(accepted.offer.answered_at)
        declined = self.act(offers["candidate-02"], "hr-1", "decline")
        self.assertEqual(declined.stage.value, "declined")
        self.assertEqual(declined.offer.status, "declined")

        self.clock.value = "2026-12-07T04:00:00+00:00"
        self.assertEqual(
            [self.store.check_offer_deadlines() for _ in range(3)], [1, 0, 0]
        )
        overdue = self.rows(
            "SELECT kind, owner_id FROM todos WHERE kind = 'offer_overdue'"
        )
        self.assertEqual(overdue, [("offer_overdue", "hr-1")])

        stats = self.store.offer_statistics(
            "hr-1", Role.HR, now=self.clock.value
        )
        self.assertEqual(len(stats), 1)
        self.assertEqual(
            stats[0],
            {
                "batch": "2026-12-07",
                "sent": 4,
                "accepted": 1,
                "declined": 1,
                "pending": 2,
                "overdue": 1,
                "rate": 0.25,
            },
        )

        extended = self.act(
            offers["candidate-04"],
            "hr-1",
            "extend",
            deadline="2026-12-10T02:00:00+00:00",
            note="候选人申请延期",
        )
        self.assertEqual(extended.stage.value, "offer_pending")
        self.assertEqual(extended.offer.batch, "2026-12-07")
        self.assertEqual(
            extended.offer.deadline, datetime.fromisoformat("2026-12-10T02:00:00+00:00")
        )
        self.assertEqual(extended.offer.status, "pending")
        self.assertEqual(
            self.rows(
                "SELECT count(*) FROM todos WHERE application_id = ?",
                (extended.id,),
            ),
            [(0,)],
        )
        self.assertEqual(self.store.check_offer_deadlines(), 0)
        stats = self.store.offer_statistics("hr-1", Role.HR, now=self.clock.value)
        self.assertEqual((stats[0]["pending"], stats[0]["overdue"]), (2, 0))
        self.assertEqual(stats[0]["rate"], 0.25)

    def test_empty_batch_has_no_rate_and_no_offers_means_no_rows(self):
        self.assertEqual(
            summarize_offers([], datetime.fromisoformat(self.clock.value)), []
        )
        stats = self.store.offer_statistics(
            "hr-1", Role.HR, batch="2099-01-01", now=self.clock.value
        )
        self.assertEqual(stats[0]["sent"], 0)
        self.assertIsNone(stats[0]["rate"])
        self.assertEqual(
            self.store.offer_statistics("hr-1", Role.HR, now=self.clock.value), []
        )

    def test_offer_deadlines_and_roles_are_validated(self):
        application = self.reach_negotiation("candidate-01")
        with self.assertRaises(InvalidDeadline):
            self.act(
                application, "hr-1", "issue",
                deadline=self.clock.value, note="过去时间",
            )
        offered = self.act(
            application, "hr-1", "issue",
            deadline="2026-12-07T03:00:00+00:00", note="模拟发出 Offer",
        )
        with self.assertRaises(InvalidDeadline):
            self.act(
                offered, "hr-1", "extend",
                deadline="2026-12-07T03:00:00+00:00", note="未延后",
            )

        self.clock.value = "2026-12-07T04:00:00+00:00"
        with self.assertRaises(InvalidDeadline):
            self.act(
                offered, "hr-1", "extend",
                deadline="2026-12-07T03:30:00+00:00", note="早于现在",
            )
        extended = self.act(
            offered, "hr-1", "extend",
            deadline="2026-12-08T04:00:00+00:00", note="延期一天",
        )
        self.assertEqual(extended.stage.value, "offer_pending")

    def test_api_issues_and_accepts_a_simulated_offer(self):
        application = self.reach_negotiation("candidate-01")
        client = self.enterContext(
            TestClient(self.app, base_url=ORIGIN, headers={"Origin": ORIGIN})
        )
        self.assertEqual(
            client.post(
                "/api/session",
                json={"account": "hr-1", "password": self.passwords["hr-1"]},
            ).status_code,
            200,
        )

        def post(**payload):
            return client.post(
                f"/api/applications/{application.id}/actions",
                json={"version": self.store.get_application(application.id).version, **payload},
                headers={"Idempotency-Key": str(uuid4())},
            )

        invalid = post(action="issue", deadline=self.clock.value, note="过去时间")
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.json()["code"], "invalid_deadline")
        issued = post(
            action="issue", deadline="2026-12-09T02:00:00+00:00", note="模拟发出 Offer"
        )
        self.assertEqual(issued.status_code, 200, issued.text)
        self.assertEqual(issued.json()["stage"], "offer_pending")
        self.assertTrue(issued.json()["offer"]["simulated"])
        accepted = post(action="accept")
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["stage"], "accepted")

    def test_batches_split_at_the_beijing_date_boundary(self):
        first = self.reach_negotiation("candidate-01")
        second = self.reach_negotiation("candidate-02")
        self.clock.value = "2026-12-07T15:30:00+00:00"
        self.act(
            first, "hr-1", "issue",
            deadline="2026-12-09T02:00:00+00:00", note="夜间批次",
        )
        self.clock.value = "2026-12-07T16:30:00+00:00"
        self.act(
            second, "hr-1", "issue",
            deadline="2026-12-09T02:00:00+00:00", note="次日批次",
        )
        stats = self.store.offer_statistics("hr-1", Role.HR, now=self.clock.value)
        self.assertEqual([row["batch"] for row in stats], ["2026-12-07", "2026-12-08"])
        self.assertEqual([row["sent"] for row in stats], [1, 1])


if __name__ == "__main__":
    unittest.main()
