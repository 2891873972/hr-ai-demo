import json
import os
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from app.ai import (
    AIOutputError,
    AIClient,
    AIConfigurationError,
    AITransportError,
    API_KEY_ENVS,
    PriceUnavailable,
    extract_fields,
    reservation_micro,
    DEFAULT_PRICING,
)
from app.resume import Page
from app.store import BUDGET_MICRO, BudgetExceeded, Store


PAGES = [Page(page=1, kind="text", text="姓名：林清禾", elapsed_ms=5)]
EXTRACT_CONTENT = {
    "items": [{"key": "name", "value": "林清禾", "page": 1, "quote": "姓名：林清禾"}]
}
EXTRACT_RESERVATION = 2_113_536


class Transport:
    def __init__(self, content=None, usage=None, error=None):
        self.content = content
        self.usage = usage
        self.error = error
        self.calls = []

    def __call__(self, body):
        self.calls.append(body)
        if self.error is not None:
            raise self.error
        response = {
            "choices": [{"message": {"content": json.dumps(self.content, ensure_ascii=False)}}]
        }
        if self.usage is not None:
            response["usage"] = self.usage
        return response


class BudgetTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db_path = Path(temp.name) / "budget.db"
        self.store = Store(self.db_path)

    def call_rows(self):
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute("SELECT * FROM ai_calls ORDER BY created_at, id")]

    def test_settled_usage_releases_the_unused_reservation(self):
        transport = Transport(EXTRACT_CONTENT, {"prompt_tokens": 100, "completion_tokens": 20})
        client = AIClient(self.store, transport=transport)

        result = extract_fields(client, PAGES)

        self.assertEqual(result.origin, "replay")
        self.assertEqual(self.store.ai_budget_used(), 100 * 2 + 20 * 8)
        row = self.call_rows()[0]
        self.assertEqual(row["purpose"], "extract")
        self.assertEqual(row["mode"], "replay")
        self.assertEqual(row["state"], "settled")
        self.assertEqual(row["reserved_micro"], EXTRACT_RESERVATION)
        self.assertEqual(row["settled_micro"], 360)
        self.assertEqual((row["input_tokens"], row["output_tokens"]), (100, 20))

    def test_budget_is_checked_before_any_request(self):
        for _ in range(4):
            self.store.reserve_ai_call(
                uuid4().hex, "extract", "deepseek-flash", "replay", EXTRACT_RESERVATION
            )
        transport = Transport(EXTRACT_CONTENT, {"prompt_tokens": 10, "completion_tokens": 5})
        client = AIClient(self.store, transport=transport)

        with self.assertRaises(BudgetExceeded):
            extract_fields(client, PAGES)

        self.assertEqual(transport.calls, [])
        self.assertEqual(len(self.call_rows()), 4)
        self.assertLessEqual(self.store.ai_budget_used(), BUDGET_MICRO)

    def test_concurrent_reservations_cannot_overspend(self):
        barrier = Barrier(2, timeout=5)

        def reserve(call_id):
            barrier.wait()
            try:
                self.store.reserve_ai_call(call_id, "extract", "deepseek-flash", "replay", 6_000_000)
                return "reserved"
            except BudgetExceeded:
                return "blocked"

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = [
                workers.submit(reserve, uuid4().hex),
                workers.submit(reserve, uuid4().hex),
            ]
            outcomes = sorted(future.result(timeout=15) for future in results)

        self.assertEqual(outcomes, ["blocked", "reserved"])
        self.assertEqual(self.store.ai_budget_used(), 6_000_000)

    def test_missing_usage_keeps_the_full_reservation(self):
        transport = Transport(EXTRACT_CONTENT, usage=None)
        client = AIClient(self.store, transport=transport)

        with self.assertRaises(AIOutputError) as caught:
            extract_fields(client, PAGES)

        self.assertEqual(caught.exception.code, "missing_usage")
        row = self.call_rows()[0]
        self.assertEqual(row["state"], "unverified")
        self.assertEqual(row["error_code"], "missing_usage")
        self.assertEqual(self.store.ai_budget_used(), EXTRACT_RESERVATION)

    def test_timeout_keeps_the_full_reservation(self):
        transport = Transport(error=TimeoutError("timed out"))
        client = AIClient(self.store, transport=transport)

        with self.assertRaises(AITransportError) as caught:
            extract_fields(client, PAGES)

        self.assertEqual(caught.exception.code, "timeout")
        row = self.call_rows()[0]
        self.assertEqual(row["state"], "unverified")
        self.assertEqual(row["error_code"], "timeout")
        self.assertEqual(self.store.ai_budget_used(), EXTRACT_RESERVATION)

    def test_ledger_survives_restart_and_retries_are_counted_separately(self):
        transport = Transport(EXTRACT_CONTENT, {"prompt_tokens": 30, "completion_tokens": 10})
        client = AIClient(self.store, transport=transport)
        extract_fields(client, PAGES)
        extract_fields(client, PAGES)

        self.assertEqual(len(self.call_rows()), 2)
        used = 2 * (30 * 2 + 10 * 8)
        self.assertEqual(self.store.ai_budget_used(), used)
        reopened = Store(self.db_path)
        self.assertEqual(reopened.ai_budget_used(), used)

    def test_unknown_price_sends_no_request_and_writes_no_ledger_row(self):
        transport = Transport(EXTRACT_CONTENT, {"prompt_tokens": 10, "completion_tokens": 5})
        client = AIClient(self.store, transport=transport, pricing=None)

        with self.assertRaises(PriceUnavailable):
            extract_fields(client, PAGES)

        self.assertEqual(transport.calls, [])
        self.assertEqual(self.call_rows(), [])
        self.assertEqual(self.store.ai_budget_used(), 0)

    def test_missing_api_key_blocks_live_client(self):
        with patch.dict(os.environ, {name: "" for name in API_KEY_ENVS}, clear=False):
            with self.assertRaises(AIConfigurationError) as caught:
                AIClient(self.store)
        self.assertEqual(caught.exception.code, "missing_api_key")

    def test_api_key_prefers_the_first_existing_environment_name(self):
        with patch.dict(
            os.environ,
            {"DEEPSEEK_API_KEY": "first", "HR_AI_DEEPSEEK_API_KEY": "second"},
            clear=True,
        ):
            client = AIClient(self.store)

        self.assertEqual(client.api_key_source, "DEEPSEEK_API_KEY")
        self.assertEqual(client.model, "deepseek-flash")

    def test_reservation_matches_documented_maximum(self):
        self.assertEqual(reservation_micro("extract", DEFAULT_PRICING), EXTRACT_RESERVATION)
        self.assertEqual(reservation_micro("question", DEFAULT_PRICING), 2_101_248)
        self.assertEqual(reservation_micro("summary", DEFAULT_PRICING), 2_101_248)


if __name__ == "__main__":
    unittest.main()
