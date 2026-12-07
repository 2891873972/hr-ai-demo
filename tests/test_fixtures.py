"""Check the user's three primary resume PDFs against the local answer key."""

import hashlib
import json
import re
import unicodedata
import unittest
from contextlib import closing
from pathlib import Path

import pypdfium2 as pdf


RESUME_DIR = Path(__file__).resolve().parents[1] / "data" / "incoming_resumes"
ANSWERS = RESUME_DIR / "primary_expected.json"
ANSWERS_SHA256 = "23d68fada3609f4aece8f7ac6e101cefe99fb3f9947b6707d985833f4f47a21f"


def normalized(value):
    return "".join(unicodedata.normalize("NFKC", value).split())


class PrimaryResumeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ANSWERS.is_file():
            raise FileNotFoundError("Missing data/incoming_resumes/primary_expected.json")
        labels = ANSWERS.read_text(encoding="utf-8")
        if hashlib.sha256(labels.encode("utf-8")).hexdigest() != ANSWERS_SHA256:
            raise AssertionError("The primary resume answer key has changed.")
        cls.cases = json.loads(labels)

    def check_resume(self, case_id):
        case = self.cases[case_id]
        path = RESUME_DIR / case["filename"]
        self.assertTrue(path.is_file(), f"Missing primary resume {case_id} in {RESUME_DIR}")
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), case["sha256"])

        with closing(pdf.PdfDocument(path)) as doc:
            self.assertEqual(len(doc), 1)
            with closing(doc[0]) as page, closing(page.get_textpage()) as textpage:
                lines = [normalized(line) for line in textpage.get_text_bounded().splitlines()]

        # PDFium returns the header after the body in these three fixed PDFs.
        # Compare complete labeled lines and keep each education record together.
        fields = {key: normalized(value) for key, value in case["fields"].items()}
        direction_line = "求职意向:" + fields["direction"]
        header_indices = [i for i, line in enumerate(lines) if line == direction_line]
        self.assertEqual(len(header_indices), 1, "Full job direction")
        header = header_indices[0]
        self.assertGreater(header, 0)
        self.assertTrue(lines[header - 1] == fields["name"], "Header name")
        city = re.compile(r"(?:^|\|)城市:([^|]+)(?:\||$)")
        cities = [m[1] for line in lines[header:] if (m := city.search(line))]
        self.assertTrue(cities == [fields["city"]], "Header city")

        school_line = re.compile(re.escape(fields["school"]) + r"\d{4}\.\d{2}-\d{4}\.\d{2}")
        major_line = f"{fields['major']}({fields['degree']})"
        self.assertTrue(
            any(school_line.fullmatch(a) and b == major_line for a, b in zip(lines, lines[1:])),
            "School, major and highest degree must belong to one education record",
        )

    def test_01_backend(self):
        self.check_resume("01")

    def test_02_data_analysis(self):
        self.check_resume("02")

    def test_03_frontend(self):
        self.check_resume("03")
