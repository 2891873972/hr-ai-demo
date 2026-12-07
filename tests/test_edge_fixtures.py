import hashlib
import json
import unittest
from contextlib import closing
from pathlib import Path

import pypdfium2 as pdf
from PIL import Image


FIXTURES = Path(__file__).resolve().parent / "fixtures"
BASE = {
    "resume_text.pdf": "major",
    "resume_scan.pdf": "city",
    "resume_image.png": "degree",
}
CONFLICT = "resume_conflict.pdf"
KEYS = {"name", "school", "degree", "major", "direction", "city"}
ANSWERS_SHA256 = "01e6af8a8147e97d1b3d0c38344200542ecef603dd1e8784f3ac7aa6337df6b5"


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Windows checkouts can change line endings without changing the labels.
        cls.labels = (FIXTURES / "expected.json").read_text(encoding="utf-8")
        cls.cases = json.loads(cls.labels)

    def test_frozen_files(self):
        digest = hashlib.sha256(self.labels.encode("utf-8")).hexdigest()
        self.assertEqual(digest, ANSWERS_SHA256)
        self.assertEqual(set(self.cases), set(BASE) | {CONFLICT})
        for filename, case in self.cases.items():
            with self.subTest(filename=filename):
                data = (FIXTURES / filename).read_bytes()
                self.assertTrue(0 < len(data) <= 10 * 1024 * 1024)
                self.assertEqual(hashlib.sha256(data).hexdigest(), case["sha256"])
                fields = case["fields"]
                self.assertEqual(set(fields), KEYS)
                for value in fields.values():
                    if value is not None:
                        self.assertIsInstance(value, str)
                        self.assertTrue(value.strip())
                self.assertTrue(case["candidate_reply"].strip())

    def test_three_missing_fields(self):
        for filename, missing in BASE.items():
            with self.subTest(filename=filename):
                case = self.cases[filename]
                self.assertEqual(case["issue"], {
                    "key": missing, "reason": "missing", "values": [],
                })
                unknown = {k for k, v in case["fields"].items() if v is None}
                self.assertEqual(unknown, {missing})
        self.assertEqual(self.cases["resume_scan.pdf"]["candidate_reply"], "南京")

    def _pdf_text(self, filename):
        with closing(pdf.PdfDocument(FIXTURES / filename)) as doc:
            self.assertEqual(len(doc), 1)
            with closing(doc[0]) as page, closing(page.get_textpage()) as text:
                return "".join(text.get_text_range().split())

    def test_text_pdf(self):
        text = self._pdf_text("resume_text.pdf")
        self.assertIn("虚构简历", text)
        self.assertNotIn("专业", text)
        for value in self.cases["resume_text.pdf"]["fields"].values():
            if value is not None:
                self.assertIn(value, text)

    def test_scan_is_image_only(self):
        filename = "resume_scan.pdf"
        self.assertEqual(self._pdf_text(filename), "")
        with closing(pdf.PdfDocument(FIXTURES / filename)) as doc:
            with closing(doc[0]) as page:
                self.assertEqual(
                    [obj.type for obj in page.get_objects()],
                    [pdf.raw.FPDF_PAGEOBJ_IMAGE],
                )

    def test_png_decodes(self):
        with Image.open(FIXTURES / "resume_image.png") as image:
            self.assertEqual(image.format, "PNG")
            self.assertLessEqual(image.width * image.height, 25_000_000)
            image.load()
            low, high = image.convert("L").getextrema()
            self.assertLess(low, high)

    def test_conflict_has_two_exclusive_claims(self):
        case = self.cases[CONFLICT]
        self.assertEqual(case["issue"], {
            "key": "city", "reason": "conflict", "values": ["南京", "苏州"],
        })
        self.assertIsNone(case["fields"]["city"])
        self.assertIn(case["candidate_reply"], case["issue"]["values"])
        text = self._pdf_text(CONFLICT)
        for key, value in case["fields"].items():
            if key != "city":
                self.assertTrue(value)
                self.assertIn(value, text)
        for city in case["issue"]["values"]:
            self.assertIn(f"唯一意向城市为{city}。", text)
