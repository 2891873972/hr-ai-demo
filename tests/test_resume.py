import json
import unicodedata
import unittest
from base64 import b64decode
from contextlib import closing
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import pypdfium2 as pdfium
from PIL import Image

from app.resume import MAX_FILE_BYTES, MAX_TEXT_CHARS, ResumeParseError, parse_resume


FIXTURES = Path(__file__).resolve().parent / "fixtures"
INCOMING = FIXTURES.parents[1] / "data" / "incoming_resumes"
PDF = "application/pdf"
PNG = "image/png"
JPEG = "image/jpeg"
OCR_TEXT = "合成图片识别文字"

# Two one-page synthetic PDFs with a PDF Standard security handler.
# The first needs an open password. The second has an empty open password.
ENCRYPTED = (
    b64decode(
        "JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2Jq"
        "CjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4KZW5kb2Jq"
        "CjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA3MiA3"
        "Ml0gL1Jlc291cmNlcyA8PCA+PiA+PgplbmRvYmoKNCAwIG9iago8PCAvRmlsdGVyIC9TdGFuZGFy"
        "ZCAvViAxIC9SIDIgL0xlbmd0aCA0MCAvTyA8ZjdkOTg2YzZkYjIyYWM3M2I4MzE3ZTViOGZiZDQ1"
        "MjJmMDAyNzliY2NmNzU4NmQyYTZiNmJiZDg1MWNiNjFhOT4gL1UgPGE0YmZkM2E4Y2IzYjYwNDI2"
        "ZTM5MGFiY2U1MDY5MjVmYmE2NjM4ZGYyZGNkMmMzMjYyMjgyNDViZGViZDg4MmE+IC9QIC00ID4+"
        "CmVuZG9iagp4cmVmCjAgNQowMDAwMDAwMDAwIDY1NTM1IGYgCjAwMDAwMDAwMDkgMDAwMDAgbiAK"
        "MDAwMDAwMDA1OCAwMDAwMCBuIAowMDAwMDAwMTE1IDAwMDAwIG4gCjAwMDAwMDAyMDEgMDAwMDAg"
        "biAKdHJhaWxlcgo8PCAvU2l6ZSA1IC9Sb290IDEgMCBSIC9FbmNyeXB0IDQgMCBSIC9JRCBbPDFl"
        "YTY5M2M4ZmI0ZGU5NjhlMTIyMWQ5ODg0ZDY3NjFhPjwxZWE2OTNjOGZiNGRlOTY4ZTEyMjFkOTg4"
        "NGQ2NzYxYT5dID4+CnN0YXJ0eHJlZgo0MDcKJSVFT0YK"
    ),
    b64decode(
        "JVBERi0xLjQKMSAwIG9iago8PCAvVHlwZSAvQ2F0YWxvZyAvUGFnZXMgMiAwIFIgPj4KZW5kb2Jq"
        "CjIgMCBvYmoKPDwgL1R5cGUgL1BhZ2VzIC9LaWRzIFszIDAgUl0gL0NvdW50IDEgPj4KZW5kb2Jq"
        "CjMgMCBvYmoKPDwgL1R5cGUgL1BhZ2UgL1BhcmVudCAyIDAgUiAvTWVkaWFCb3ggWzAgMCA3MiA3"
        "Ml0gL1Jlc291cmNlcyA8PCA+PiA+PgplbmRvYmoKNCAwIG9iago8PCAvRmlsdGVyIC9TdGFuZGFy"
        "ZCAvViAxIC9SIDIgL0xlbmd0aCA0MCAvTyA8YmIwM2E1ZjdiODI3NTQ1ZGE4NTQ1Mzc5MTUyMzZj"
        "OTU5MDcyMzc3Zjk1NWNkYzUyYzdlY2VkZGMzNDkwMjZmZD4gL1UgPGVmNzU1MzY1NjY0OWRiMzdm"
        "ZTdhY2MyZjA4MTAxMDlkMWY3ODdiMjdlNDlmNGI3ZjI3ODZkYzEyZjBhNDUzYjM+IC9QIC00ID4+"
        "CmVuZG9iagp4cmVmCjAgNQowMDAwMDAwMDAwIDY1NTM1IGYgCjAwMDAwMDAwMDkgMDAwMDAgbiAK"
        "MDAwMDAwMDA1OCAwMDAwMCBuIAowMDAwMDAwMTE1IDAwMDAwIG4gCjAwMDAwMDAyMDEgMDAwMDAg"
        "biAKdHJhaWxlcgo8PCAvU2l6ZSA1IC9Sb290IDEgMCBSIC9FbmNyeXB0IDQgMCBSIC9JRCBbPDVk"
        "NDk2MTdmZDBjMzRiODYyNjIyNjhmODBjNjc4MTgyPjw1ZDQ5NjE3ZmQwYzM0Yjg2MjYyMjY4Zjgw"
        "YzY3ODE4Mj5dID4+CnN0YXJ0eHJlZgo0MDcKJSVFT0YK"
    ),
)


def compact(text):
    return "".join(unicodedata.normalize("NFKC", text).split())


def image_bytes(format_name, mode="RGB", color="white"):
    with Image.new(mode, (120, 72), color) as image, BytesIO() as output:
        image.save(output, format=format_name)
        return output.getvalue()


class ResumeTests(unittest.TestCase):
    def test_three_user_resumes_use_text_layer_and_restore_header_order(self):
        labels = json.loads((INCOMING / "primary_expected.json").read_text(encoding="utf-8"))
        self.assertEqual(len(labels), 3)
        ocr = Mock(side_effect=AssertionError("text PDF must skip OCR"))
        for sample_id, expected in sorted(labels.items()):
            with self.subTest(sample=sample_id):
                pages = parse_resume((INCOMING / expected["filename"]).read_bytes(), PDF, ocr=ocr)
                self.assertEqual([(page.page, page.kind) for page in pages], [(1, "text")])
                page, = pages
                self.assertGreaterEqual(page.elapsed_ms, 0)
                text = compact(page.text)
                self.assertIn("求职意向", text[:250])
                self.assertTrue(all(compact(value) in text for value in expected["fields"].values()))
        ocr.assert_not_called()

    def test_mixed_pdf_routes_only_the_scanned_page_to_ocr(self):
        with (
            closing(pdfium.PdfDocument.new()) as document,
            closing(pdfium.PdfDocument(FIXTURES / "resume_text.pdf")) as text_doc,
            closing(pdfium.PdfDocument(FIXTURES / "resume_scan.pdf")) as scan_doc,
            BytesIO() as output,
        ):
            document.import_pages(text_doc)
            document.import_pages(scan_doc)
            document.import_pages(text_doc)
            document.save(output)
            mixed = output.getvalue()
        ocr = Mock(return_value=OCR_TEXT)
        pages = parse_resume(mixed, PDF, ocr=ocr)
        self.assertEqual([(p.page, p.kind) for p in pages], [(1, "text"), (2, "ocr"), (3, "text")])
        self.assertEqual(pages[1].text, OCR_TEXT)
        self.assertEqual(pages[0].text, pages[2].text)
        ocr.assert_called_once()

    def test_scanned_pdf_png_and_jpeg_are_rgb_images(self):
        inputs = [
            ("PDF", (FIXTURES / "resume_scan.pdf").read_bytes(), PDF),
            ("PNG", (FIXTURES / "resume_image.png").read_bytes(), PNG),
            ("JPEG", image_bytes("JPEG"), JPEG),
        ]

        def read(image):
            self.assertEqual(image.mode, "RGB")
            self.assertGreater(image.width * image.height, 0)
            return OCR_TEXT

        for label, data, mime in inputs:
            with self.subTest(label=label):
                ocr = Mock(side_effect=read)
                result, = parse_resume(data, mime, ocr=ocr)
                self.assertEqual((result.page, result.kind, result.text), (1, "ocr", OCR_TEXT))
                ocr.assert_called_once()

    def test_alpha_is_rendered_on_white_background(self):
        def read(image):
            self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
            return OCR_TEXT

        parse_resume(image_bytes("PNG", "RGBA", (0, 0, 0, 0)), PNG, ocr=read)

    def test_bad_input_is_rejected_before_ocr(self):
        png = image_bytes("PNG")
        for data, mime, code, status in (
            (b"", PDF, "empty_file", 422),
            (b"%PDF-1.4\ninvalid", PDF, "invalid_file", 422),
            (png[:12], PNG, "invalid_file", 422),
            (png, PDF, "unsupported_format", 415),
            (png, "text/html", "unsupported_format", 415),
            (b"x" * (MAX_FILE_BYTES + 1), PDF, "file_limit", 413),
        ):
            with self.subTest(code=code, mime=mime):
                ocr = Mock()
                with self.assertRaises(ResumeParseError) as context:
                    parse_resume(data, mime, ocr=ocr)
                self.assertEqual((context.exception.code, context.exception.status_code), (code, status))
                ocr.assert_not_called()

    def test_encrypted_pdf_is_rejected_even_when_it_opens_without_a_password(self):
        for data in ENCRYPTED:
            with self.subTest(open_password=data == ENCRYPTED[0]):
                ocr = Mock()
                with self.assertRaises(ResumeParseError) as context:
                    parse_resume(data, PDF, ocr=ocr)
                self.assertEqual(context.exception.code, "encrypted_pdf")
                ocr.assert_not_called()

    def test_page_count_is_checked_before_ocr(self):
        with closing(pdfium.PdfDocument.new()) as document, BytesIO() as output:
            for _ in range(6):
                with closing(document.new_page(100, 150)):
                    pass
            document.save(output)
            data = output.getvalue()
        ocr = Mock()
        with self.assertRaises(ResumeParseError) as context:
            parse_resume(data, PDF, ocr=ocr)
        self.assertEqual((context.exception.code, context.exception.status_code), ("page_limit", 413))
        ocr.assert_not_called()

    def test_pixel_and_text_limits_are_applied(self):
        png = image_bytes("PNG")
        ocr = Mock()
        with patch("app.resume.MAX_PIXELS", 8_000):
            with self.assertRaises(ResumeParseError) as context:
                parse_resume(png, PNG, ocr=ocr)
        self.assertEqual(context.exception.code, "pixel_limit")
        ocr.assert_not_called()

        ocr.return_value = "字" * (MAX_TEXT_CHARS + 1)
        with self.assertRaises(ResumeParseError) as context:
            parse_resume(png, PNG, ocr=ocr)
        self.assertEqual(context.exception.code, "text_limit")

    def test_blank_image_keeps_manual_intake_error(self):
        with self.assertRaises(ResumeParseError) as context:
            parse_resume(image_bytes("PNG"), PNG, ocr=lambda _image: " \n ")
        self.assertEqual(context.exception.code, "no_text")
