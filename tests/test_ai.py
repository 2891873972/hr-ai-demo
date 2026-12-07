import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from app.ai import (
    AIClient,
    AIOutputError,
    Fact,
    Issue,
    build_summary,
    extract_fields,
    generate_questions,
)
from app.contracts import FieldKey
from app.resume import Page
from app.store import Store


FIXTURES = Path(__file__).with_name("fixtures") / "ai"


def replay(name):
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    assert data["replay"] is True
    return data["content"], data["usage"]


class Transport:
    def __init__(self, content, usage=None):
        self.content = content
        self.usage = usage
        self.calls = []

    def __call__(self, body):
        self.calls.append(body)
        text = (
            self.content
            if isinstance(self.content, str)
            else json.dumps(self.content, ensure_ascii=False)
        )
        response = {"choices": [{"message": {"content": text}}]}
        if self.usage is not None:
            response["usage"] = self.usage
        return response


def resume_pages():
    return [
        Page(
            page=1,
            kind="text",
            text=(
                "姓名：林清禾\n学校：青岚理工学院\n学历：本科\n"
                "专业：计算机科学与技术\n求职方向：后端开发"
            ),
            elapsed_ms=8,
        ),
        Page(
            page=2,
            kind="text",
            text="期望工作地：杭州\n到岗时间：一个月内",
            elapsed_ms=6,
        ),
    ]


class AIClientCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / "ai.db")

    def client(self, content, usage):
        return AIClient(self.store, transport=Transport(content, usage))


class ExtractionTests(AIClientCase):
    def test_replay_extraction_keeps_sources_and_marks_origin(self):
        content, usage = replay("extract_replay.json")
        result = extract_fields(self.client(content, usage), resume_pages())

        self.assertEqual(result.origin, "replay")
        fields = {field.key: field for field in result.fields}
        self.assertEqual(len(fields), 7)
        self.assertEqual(fields[FieldKey.NAME].value, "林清禾")
        self.assertEqual(fields[FieldKey.NAME].state, "extracted")
        self.assertEqual(fields[FieldKey.CITY].value, "杭州")
        self.assertEqual(fields[FieldKey.CITY].sources[0].page, 2)
        self.assertEqual(fields[FieldKey.CITY].sources[0].kind, "text")
        self.assertEqual(fields[FieldKey.AVAILABILITY].value, "一个月内")
        ledger = self.store.get_ai_call(self.store_call_id())
        self.assertEqual((ledger["purpose"], ledger["mode"]), ("extract", "replay"))

    def store_call_id(self):
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            return conn.execute("SELECT id FROM ai_calls").fetchone()[0]

    def test_forged_quote_or_page_is_rejected(self):
        bad_quote = {
            "items": [{"key": "name", "value": "林清禾", "page": 1, "quote": "姓名：林清禾（伪造）"}]
        }
        bad_page = {
            "items": [{"key": "name", "value": "林清禾", "page": 3, "quote": "姓名：林清禾"}]
        }
        for content in (bad_quote, bad_page):
            with self.subTest(content=content):
                with self.assertRaises(AIOutputError) as caught:
                    extract_fields(self.client(content, {"prompt_tokens": 10, "completion_tokens": 5}), resume_pages())
                self.assertEqual(caught.exception.code, "invalid_source")

    def test_different_values_for_one_field_become_a_conflict(self):
        pages = [
            Page(page=1, kind="text", text="城市：苏州", elapsed_ms=1),
            Page(page=2, kind="text", text="期望工作地：南京", elapsed_ms=1),
        ]
        content = {
            "items": [
                {"key": "city", "value": "苏州", "page": 1, "quote": "城市：苏州"},
                {"key": "city", "value": "南京", "page": 2, "quote": "期望工作地：南京"},
            ]
        }
        fields = {
            field.key: field
            for field in extract_fields(
                self.client(content, {"prompt_tokens": 10, "completion_tokens": 5}), pages
            ).fields
        }

        self.assertEqual(fields[FieldKey.CITY].state, "conflict")
        self.assertIsNone(fields[FieldKey.CITY].value)
        self.assertEqual(len(fields[FieldKey.CITY].sources), 2)
        self.assertEqual(fields[FieldKey.SCHOOL].state, "missing")

    def test_unmentioned_fields_stay_empty_without_inference(self):
        content = {
            "items": [
                {"key": "school", "value": "青岚理工学院", "page": 1, "quote": "学校：青岚理工学院"}
            ]
        }
        fields = {
            field.key: field
            for field in extract_fields(
                self.client(content, {"prompt_tokens": 10, "completion_tokens": 5}),
                resume_pages(),
            ).fields
        }

        self.assertEqual(fields[FieldKey.SCHOOL].state, "extracted")
        for key in (FieldKey.NAME, FieldKey.DEGREE, FieldKey.DIRECTION, FieldKey.CITY):
            self.assertEqual(fields[key].state, "missing")
            self.assertIsNone(fields[key].value)

    def test_ocr_pages_are_labelled_as_ocr_sources(self):
        pages = [Page(page=1, kind="ocr", text="姓名：周亦安", elapsed_ms=10)]
        content = {
            "items": [{"key": "name", "value": "周亦安", "page": 1, "quote": "姓名：周亦安"}]
        }
        field = extract_fields(
            self.client(content, {"prompt_tokens": 10, "completion_tokens": 5}), pages
        ).fields[0]
        self.assertEqual(field.sources[0].kind, "ocr")

    def test_blank_and_truncated_output_are_rejected(self):
        for content, code in (("   ", "empty_output"), ('{"items": [', "invalid_json")):
            with self.subTest(code=code):
                with self.assertRaises(AIOutputError) as caught:
                    extract_fields(
                        self.client(content, {"prompt_tokens": 10, "completion_tokens": 5}),
                        resume_pages(),
                    )
                self.assertEqual(caught.exception.code, code)


class QuestionTests(AIClientCase):
    ISSUES = [
        Issue(FieldKey.SCHOOL, "missing"),
        Issue(FieldKey.DEGREE, "missing"),
        Issue(FieldKey.MAJOR, "missing"),
        Issue(FieldKey.CITY, "conflict", ("苏州", "南京")),
    ]

    def test_four_questions_cover_the_three_gaps_and_city_conflict(self):
        content, usage = replay("questions_replay.json")
        questions = generate_questions(self.client(content, usage), self.ISSUES)

        self.assertEqual(len(questions), 4)
        self.assertEqual([question.key for question in questions], [issue.key for issue in self.ISSUES])
        self.assertTrue(all(question.origin == "replay" for question in questions))
        self.assertTrue(all(question.prompt for question in questions))

    def test_missing_availability_is_asked(self):
        transport = Transport(
            {"questions": [{"key": "availability", "prompt": "请补充到岗时间。"}]},
            {"prompt_tokens": 10, "completion_tokens": 5},
        )
        questions = generate_questions(
            AIClient(self.store, transport=transport),
            [Issue(FieldKey.AVAILABILITY, "missing")],
        )

        self.assertEqual([question.key for question in questions], [FieldKey.AVAILABILITY])
        self.assertEqual(len(transport.calls), 1)

    def test_question_key_set_must_match_the_pending_fields(self):
        content, usage = replay("questions_replay.json")
        missing = {**content, "questions": content["questions"][:3]}
        extra = {
            **content,
            "questions": [*content["questions"], {"key": "name", "prompt": "请补充姓名。"}],
        }
        duplicate = {
            **content,
            "questions": [*content["questions"], {"key": "school", "prompt": "请再补充学校。"}],
        }

        for payload, code in (
            (missing, "missing_question"),
            (extra, "unexpected_question"),
            (duplicate, "unexpected_question"),
        ):
            with self.subTest(code=code):
                with self.assertRaises(AIOutputError) as caught:
                    generate_questions(self.client(payload, usage), self.ISSUES)
                self.assertEqual(caught.exception.code, code)


class SummaryTests(AIClientCase):
    FACTS = [
        Fact("f1", FieldKey.SCHOOL, "青岚理工学院"),
        Fact("f2", FieldKey.DEGREE, "本科"),
        Fact("f3", FieldKey.MAJOR, "计算机科学与技术"),
        Fact("f4", FieldKey.DIRECTION, "后端开发"),
        Fact("f5", FieldKey.CITY, "杭州"),
    ]

    def test_summary_is_traceable_and_includes_number_job_and_todo(self):
        content, usage = replay("summary_replay.json")
        result = build_summary(
            self.client(content, usage),
            self.FACTS,
            job_title="后端开发",
            application_id="app-123",
        )

        self.assertEqual(result.origin, "replay")
        self.assertIn("应聘编号：app-123", result.text)
        self.assertIn("岗位：后端开发", result.text)
        self.assertIn("学校：青岚理工学院", result.text)
        self.assertIn("学历为本科", result.text)
        self.assertIn("意向工作地：杭州", result.text)
        self.assertTrue(result.text.endswith("待办：等待 HR 初筛。"))
        self.assertIn("f5", result.fact_ids)
        self.assertEqual(self.store.get_ai_call(self.store_call_id())["purpose"], "summary")

    def store_call_id(self):
        with closing(sqlite3.connect(self.store.db_path)) as conn:
            return conn.execute("SELECT id FROM ai_calls").fetchone()[0]

    def test_name_and_other_forbidden_fields_are_rejected_before_the_call(self):
        transport = Transport({"clauses": []}, {"prompt_tokens": 10, "completion_tokens": 5})
        client = AIClient(self.store, transport=transport)

        with self.assertRaises(AIOutputError) as caught:
            build_summary(
                client,
                [Fact("f1", FieldKey.NAME, "林清禾")],
                job_title="后端开发",
                application_id="app-123",
            )

        self.assertEqual(caught.exception.code, "forbidden_fact")
        self.assertEqual(transport.calls, [])

    def test_confirmed_city_must_be_referenced(self):
        content = {"clauses": [{"fact_id": fact_id, "phrasing": "brief"} for fact_id in ("f1", "f2", "f3", "f4")]}
        with self.assertRaises(AIOutputError) as caught:
            build_summary(
                self.client(content, {"prompt_tokens": 10, "completion_tokens": 5}),
                self.FACTS,
                job_title="后端开发",
                application_id="app-123",
            )
        self.assertEqual(caught.exception.code, "missing_city")

    def test_unknown_duplicate_and_bad_phrasing_are_rejected(self):
        cases = (
            ([{"fact_id": "f9", "phrasing": "brief"}], "unknown_fact"),
            (
                [
                    {"fact_id": "f5", "phrasing": "brief"},
                    {"fact_id": "f5", "phrasing": "full"},
                ],
                "duplicate_fact",
            ),
            ([{"fact_id": "f5", "phrasing": "verbose"}], "invalid_phrasing"),
        )
        for clauses, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(AIOutputError) as caught:
                    build_summary(
                        self.client({"clauses": clauses}, {"prompt_tokens": 10, "completion_tokens": 5}),
                        self.FACTS,
                        job_title="后端开发",
                        application_id="app-123",
                    )
                self.assertEqual(caught.exception.code, code)


if __name__ == "__main__":
    unittest.main()
