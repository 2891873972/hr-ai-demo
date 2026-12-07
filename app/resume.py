"""Read local resume files and preserve one result per page."""

import os
import unicodedata
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from math import ceil, isfinite
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Literal

import pypdfium2 as pdfium
from PIL import Image, ImageOps


MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_PAGES = 5
MAX_PIXELS = 25_000_000
MAX_TEXT_CHARS = 20_000
PDF_DPI = 200
PDF_SCALE = PDF_DPI / 72
LINE_TOLERANCE = 4
FORMATS = {
    "application/pdf": (b"%PDF-", "PDF"),
    "image/png": (b"\x89PNG\r\n\x1a\n", "PNG"),
    "image/jpeg": (b"\xff\xd8\xff", "JPEG"),
}


@dataclass(frozen=True, slots=True)
class Page:
    page: int
    kind: Literal["text", "ocr"]
    text: str
    elapsed_ms: int


class ResumeParseError(ValueError):
    def __init__(self, code: str, status_code: int, message: str):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class TextBox:
    left: float
    right: float
    center: float
    height: float
    text: str


def _join_lines(boxes: list[TextBox], tolerance: float) -> str:
    lines = []
    for box in sorted(boxes, key=lambda box: (box.center, box.left)):
        if not lines or box.center - lines[-1][0].center > tolerance:
            lines.append([])
        lines[-1].append(box)

    result = []
    for line in lines:
        ordered = sorted(line, key=lambda box: box.left)
        parts = [ordered[0].text]
        for previous, current in zip(ordered, ordered[1:]):
            gap = current.left - previous.right
            if (gap > max(0.8, min(previous.height, current.height) * 0.22)
                    and not previous.text[-1].isspace() and not current.text[0].isspace()):
                parts.append(" ")
            parts.append(current.text)
        result.append("".join(parts).strip())
    return "\n".join(result)


def _display_box(coords: tuple, rotation: int, character: str) -> TextBox:
    left, bottom, right, top = coords
    if rotation == 90:
        left, bottom, right, top = bottom, -right, top, -left
    elif rotation == 180:
        left, bottom, right, top = -right, -top, -left, -bottom
    elif rotation == 270:
        left, bottom, right, top = -top, left, -bottom, right
    return TextBox(left, right, -(bottom + top) / 2, max(0, top - bottom), character)


def _text_layer(page, remaining: int) -> str:
    boxes = []
    rotation = page.get_rotation()
    with closing(page.get_textpage()) as text_page:
        for index in range(text_page.count_chars()):
            codepoint = pdfium.raw.FPDFText_GetUnicode(text_page, index)
            if not 0 < codepoint <= 0x10FFFF:
                continue
            char = chr(codepoint)
            if not char.isprintable() or char == "\ufffd" or unicodedata.category(char) == "Co":
                continue
            coords = text_page.get_charbox(index)
            if not all(isfinite(value) for value in coords):
                continue
            boxes.append(_display_box(coords, rotation, char))
            if len(boxes) > remaining:
                raise _text_limit()

    text = _join_lines(boxes, LINE_TOLERANCE)
    return text if any(char.isalnum() for char in text) else ""


def _text_limit() -> ResumeParseError:
    return ResumeParseError("text_limit", 413, "简历识别文字超过 20,000 字符")


def _check_pixels(width: int, height: int):
    if width * height > MAX_PIXELS:
        raise ResumeParseError("pixel_limit", 413, "图像超过 2,500 万像素")


def _rgb_image(image: Image.Image) -> Image.Image:
    if "A" in image.getbands() or "transparency" in image.info:
        with image.convert("RGBA") as rgba:
            background = Image.new("RGB", image.size, "white")
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background
    return image.convert("RGB")


def _ocr_image(data: bytes, format_name: str, read_image: Callable[[Image.Image], str]) -> str:
    try:
        with Image.open(BytesIO(data), formats=[format_name]) as image:
            _check_pixels(*image.size)
            if getattr(image, "n_frames", 1) != 1:
                raise ResumeParseError("unsupported_format", 415, "请使用单帧 PNG 或 JPEG 图片")
            image.load()
            with ImageOps.exif_transpose(image) as oriented, _rgb_image(oriented) as rgb:
                return read_image(rgb).strip()
    except Image.DecompressionBombError:
        raise ResumeParseError("pixel_limit", 413, "图像超过 2,500 万像素") from None
    except (OSError, SyntaxError):
        raise ResumeParseError("invalid_file", 422, "图片损坏或无法解码") from None


def _read_pdf(data: bytes, read_image: Callable[[Image.Image], str]) -> list[Page]:
    try:
        with closing(pdfium.PdfDocument(data)) as document:
            if pdfium.raw.FPDF_GetSecurityHandlerRevision(document) >= 0:
                raise ResumeParseError("encrypted_pdf", 422, "请移除 PDF 加密后重新上传")
            page_count = len(document)
            if page_count == 0:
                raise ResumeParseError("invalid_file", 422, "PDF 没有可读取的页面")
            if page_count > MAX_PAGES:
                raise ResumeParseError("page_limit", 413, "PDF 超过 5 页")

            pages = []
            remaining = MAX_TEXT_CHARS
            for index in range(page_count):
                started = perf_counter()
                with closing(document[index]) as page:
                    width, height = page.get_size()
                    if not all(isfinite(side) and side > 0 for side in (width, height)):
                        raise ResumeParseError("invalid_file", 422, "PDF 页面尺寸无效")
                    text = _text_layer(page, remaining)
                    kind = "text"
                    if not text:
                        kind = "ocr"
                        _check_pixels(ceil(width * PDF_SCALE), ceil(height * PDF_SCALE))
                        with closing(page.render(scale=PDF_SCALE)) as bitmap:
                            with bitmap.to_pil() as image, _rgb_image(image) as rgb:
                                text = read_image(rgb).strip()
                remaining -= len(text)
                if remaining < 0:
                    raise _text_limit()
                pages.append(Page(index + 1, kind, text, round((perf_counter() - started) * 1000)))
            return pages
    except pdfium.PdfiumError as error:
        if getattr(error, "err_code", None) == pdfium.raw.FPDF_ERR_PASSWORD:
            raise ResumeParseError("encrypted_pdf", 422, "请移除 PDF 加密后重新上传") from None
        raise ResumeParseError("invalid_file", 422, "PDF 损坏或有页面无法读取") from None


class LocalPaddleOCR:
    """Load the bundled mobile models only when an image needs OCR."""

    def __init__(self, models_dir: Path):
        self._models_dir = models_dir
        self._lock = Lock()
        self._pipeline = None

    def _load(self):
        detection = self._models_dir / "PP-OCRv5_mobile_det_infer"
        recognition = self._models_dir / "PP-OCRv5_mobile_rec_infer"
        required = ("inference.json", "inference.pdiparams", "inference.yml")
        if not all((model / name).is_file() for model in (detection, recognition) for name in required):
            raise ResumeParseError("ocr_unavailable", 503, "缺少本地 OCR 模型文件")
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        from paddleocr import PaddleOCR

        return PaddleOCR(
            text_detection_model_name="PP-OCRv5_mobile_det",
            text_detection_model_dir=str(detection),
            text_recognition_model_name="PP-OCRv5_mobile_rec",
            text_recognition_model_dir=str(recognition),
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            device="cpu",
            cpu_threads=2,
            enable_mkldnn=False,
        )

    def __call__(self, image: Image.Image) -> str:
        try:
            import numpy as np

            with self._lock:
                if self._pipeline is None:
                    self._pipeline = self._load()
                # PaddleOCR takes OpenCV-style BGR arrays.
                result, = self._pipeline.predict(np.asarray(image)[:, :, ::-1].copy())
            boxes = []
            for polygon, text in zip(result["rec_polys"], result["rec_texts"], strict=True):
                text = text.strip()
                if not text:
                    continue
                xs, ys = zip(*polygon)
                low, high = float(min(ys)), float(max(ys))
                boxes.append(TextBox(float(min(xs)), float(max(xs)), (low + high) / 2, high - low, text))
            return _join_lines(boxes, LINE_TOLERANCE * PDF_SCALE)
        except ResumeParseError:
            raise
        except (ImportError, OSError, RuntimeError, ValueError, KeyError):
            raise ResumeParseError("ocr_failed", 503, "本地 OCR 无法处理此页面，请重试或手工录入") from None


_LOCAL_OCR = LocalPaddleOCR(Path(__file__).resolve().parents[1] / "data")


def parse_resume(data: bytes, mime: str, *, ocr: Callable[[Image.Image], str] = _LOCAL_OCR) -> list[Page]:
    """Validate and read a PDF, PNG or JPEG. The MIME and byte signature must agree."""
    if not data:
        raise ResumeParseError("empty_file", 422, "请上传非空简历")
    if len(data) > MAX_FILE_BYTES:
        raise ResumeParseError("file_limit", 413, "简历文件超过 10 MiB")

    mime = mime.split(";", 1)[0].strip().lower()
    file_format = FORMATS.get(mime)
    if file_format is None or not data.startswith(file_format[0]):
        raise ResumeParseError("unsupported_format", 415, "文件内容和 PDF、PNG 或 JPEG 类型不匹配")

    if mime == "application/pdf":
        pages = _read_pdf(data, ocr)
    else:
        started = perf_counter()
        text = _ocr_image(data, file_format[1], ocr)
        if len(text) > MAX_TEXT_CHARS:
            raise _text_limit()
        pages = [Page(1, "ocr", text, round((perf_counter() - started) * 1000))]

    if not any(page.text for page in pages):
        raise ResumeParseError("no_text", 422, "未识别到简历文字，可改为手工录入")
    return pages
