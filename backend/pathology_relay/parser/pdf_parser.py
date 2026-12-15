"""Per-page PDF text extraction with normalized display coordinates."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Protocol

import pymupdf

from pathology_relay.parser.ocr import OcrEngine

logger = logging.getLogger(__name__)

MIN_ALNUM = 30


class OcrLike(Protocol):
    def recognize(self, image) -> list[dict[str, Any]]: ...


def parse_pdf(
    path: str | Path,
    *,
    ocr: bool = True,
    ocr_engine: OcrLike | None = None,
    ocr_lang: str = "en",
) -> dict[str, Any]:
    path = Path(path)
    document = pymupdf.open(path)
    try:
        return _parse_document(
            document,
            source_name=path.name,
            ocr=ocr,
            ocr_engine=ocr_engine,
            ocr_lang=ocr_lang,
        )
    finally:
        document.close()


def _parse_document(
    document: pymupdf.Document,
    *,
    source_name: str,
    ocr: bool,
    ocr_engine: OcrLike | None,
    ocr_lang: str = "en",
) -> dict[str, Any]:
    pages: list[dict[str, Any]] = []
    blocks: list[dict[str, Any]] = []
    engine = ocr_engine
    for index, page in enumerate(document):
        page_number = index + 1
        try:
            page_blocks, page_info = _parse_page(
                page,
                page_number,
                ocr=ocr,
                engine_holder=[engine],
                ocr_lang=ocr_lang,
            )
            engine = engine_holder_current(engine, page_info)
            pages.append(page_info)
            blocks.extend(page_blocks)
        except Exception as exc:  # a bad page must not discard the rest of the file
            logger.exception("page %s failed", page_number)
            pages.append(
                {
                    "page": page_number,
                    "width": None,
                    "height": None,
                    "rotation": None,
                    "parser": "failed",
                    "failure_reason": f"{type(exc).__name__}: {exc}",
                    "native_character_count": 0,
                    "image_area_ratio": None,
                }
            )
    return {
        "source_name": source_name,
        "asset_type": "pdf",
        "page_count": document.page_count,
        "pages": pages,
        "blocks": blocks,
    }


def engine_holder_current(engine: OcrLike | None, page_info: dict[str, Any]) -> OcrLike | None:
    cached = page_info.pop("_engine", None)
    return cached if cached is not None else engine


def _parse_page(
    page: pymupdf.Page,
    page_number: int,
    *,
    ocr: bool,
    engine_holder: list[OcrLike | None],
    ocr_lang: str = "en",
):
    width = float(page.rect.width)
    height = float(page.rect.height)
    native_blocks = _native_blocks(page, page_number, width, height)
    native_text = "\n".join(block["text"] for block in native_blocks)
    usable, reason = native_text_usable(native_text, _image_area_ratio(page))
    info = {
        "page": page_number,
        "width": width,
        "height": height,
        "rotation": int(page.rotation),
        "parser": "native_pdf" if usable else "pending",
        "failure_reason": None if usable else reason,
        "native_character_count": len(re.sub(r"\s+", "", native_text)),
        "image_area_ratio": _image_area_ratio(page),
    }
    if usable:
        info["failure_reason"] = None
        return native_blocks, info
    if not ocr:
        info["parser"] = "failed"
        info["failure_reason"] = f"native_unusable:{reason}; ocr_disabled"
        return [], info
    engine = engine_holder[0]
    if engine is None:
        engine = OcrEngine(lang=ocr_lang)
        engine_holder[0] = engine
        info["_engine"] = engine
    if not engine.available:
        info["parser"] = "failed"
        info["failure_reason"] = f"native_unusable:{reason}; ocr_unavailable: {engine.unavailable_reason}"
        logger.error("page %s OCR unavailable: %s", page_number, engine.unavailable_reason)
        return [], info
    try:
        image = _render_page(page)
        recognized = engine.recognize(image)
    except Exception as exc:
        logger.exception("OCR failed on page %s", page_number)
        info["parser"] = "failed"
        info["failure_reason"] = f"native_unusable:{reason}; ocr_failed: {type(exc).__name__}: {exc}"
        return [], info
    ocr_blocks = []
    for item in recognized:
        text = (item.get("text") or "").strip()
        if not text:
            continue
        bbox = _clamp_bbox(item.get("bbox"))
        if bbox is None:
            continue
        ocr_blocks.append(
            {
                "block_id": f"p{page_number}-b{len(ocr_blocks):04d}",
                "page": page_number,
                "text": text,
                "bbox": bbox,
                "source": "ocr",
                "confidence": _confidence(item.get("confidence")),
            }
        )
    if not ocr_blocks:
        info["parser"] = "failed"
        info["failure_reason"] = f"native_unusable:{reason}; ocr_returned_no_text"
        return [], info
    info["parser"] = "ocr"
    info["failure_reason"] = None
    return ocr_blocks, info


def native_text_usable(text: str, image_area_ratio: float) -> tuple[bool, str]:
    compact = re.sub(r"\s+", "", text or "")
    alnum = re.findall(r"[A-Za-z0-9]", compact)
    cjk = re.findall(r"[\u4e00-\u9fff]", compact)
    if len(cjk) >= 20:
        if image_area_ratio > 0.85 and len(cjk) + len(alnum) < 80:
            return False, "image_dominant_short_text"
        return True, "native_text_ok"
    if len(alnum) < MIN_ALNUM:
        return False, "too_few_alphanumeric_characters"
    letters = re.findall(r"[A-Za-z]", compact)
    if len(letters) / max(len(compact), 1) < 0.25:
        return False, "low_letter_ratio"
    if compact.count("\ufffd") > 3 or compact.count("�") > 3:
        return False, "replacement_characters"
    if image_area_ratio > 0.85 and len(alnum) < 80:
        return False, "image_dominant_short_text"
    if image_area_ratio > 0.75 and _text_layer_is_abnormal(text):
        return False, "abnormal_text_layer_on_scan"
    return True, "native_text_ok"


def _text_layer_is_abnormal(text: str) -> bool:
    """A full-page scan can carry a broken hidden text layer."""
    tokens = re.findall(r"[A-Za-z0-9']+", text or "")
    if not tokens:
        return True
    single_ratio = sum(1 for token in tokens if len(token) == 1) / len(tokens)
    long_words = [token for token in tokens if len(token) >= 4]
    vowel_ratio = (
        sum(1 for token in long_words if re.search(r"[AEIOUaeiou]", token)) / len(long_words)
        if long_words
        else 0.0
    )
    stroke_runs = len(re.findall(r"\bI{3,}\b", text or ""))
    return single_ratio > 0.12 or vowel_ratio < 0.6 or stroke_runs >= 3


def _native_blocks(page: pymupdf.Page, page_number: int, width: float, height: float) -> list[dict[str, Any]]:
    payload = page.get_text("dict")
    raw: list[dict[str, Any]] = []
    for block in payload.get("blocks") or []:
        if block.get("type") != 0:
            continue
        for line in block.get("lines") or []:
            text = "".join(span.get("text", "") for span in line.get("spans") or []).strip()
            if not text:
                continue
            bbox = _normalize_pdf_bbox(page, line.get("bbox"), width, height)
            if bbox is None:
                continue
            raw.append({"text": text, "bbox": bbox})
    raw.sort(key=lambda item: (round(item["bbox"][1], 4), round(item["bbox"][0], 4)))
    blocks = []
    for index, item in enumerate(raw):
        blocks.append(
            {
                "block_id": f"p{page_number}-b{index:04d}",
                "page": page_number,
                "text": item["text"],
                "bbox": item["bbox"],
                "source": "native_pdf",
                "confidence": None,
            }
        )
    return blocks


def _normalize_pdf_bbox(page: pymupdf.Page, bbox: Any, width: float, height: float) -> list[float] | None:
    if not bbox or width <= 0 or height <= 0:
        return None
    rect = pymupdf.Rect(bbox) * page.rotation_matrix
    return _clamp_bbox([rect.x0 / width, rect.y0 / height, rect.width / width, rect.height / height])


def _clamp_bbox(bbox: Any) -> list[float] | None:
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        x, y, w, h = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return None
    if w < 0:
        x, w = x + w, -w
    if h < 0:
        y, h = y + h, -h
    x = min(max(x, 0.0), 1.0)
    y = min(max(y, 0.0), 1.0)
    w = min(max(w, 0.0), 1.0 - x)
    h = min(max(h, 0.0), 1.0 - y)
    return [round(x, 6), round(y, 6), round(w, 6), round(h, 6)]


def _image_area_ratio(page: pymupdf.Page) -> float:
    page_area = float(page.rect.width * page.rect.height)
    if page_area <= 0:
        return 0.0
    covered = 0.0
    try:
        images = page.get_image_info()
    except Exception:
        images = []
    for image in images:
        bbox = image.get("bbox")
        if not bbox:
            continue
        rect = pymupdf.Rect(bbox)
        covered += max(rect.width, 0) * max(rect.height, 0)
    return min(covered / page_area, 1.0)


def _render_page(page: pymupdf.Page):
    from PIL import Image

    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=False)
    return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)


def _confidence(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 1.0:
        number = number / 100.0
    return round(min(max(number, 0.0), 1.0), 4)
