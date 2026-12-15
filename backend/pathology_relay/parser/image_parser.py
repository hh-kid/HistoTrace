"""Label image OCR. Boxes stay normalized to the image, origin at the top left."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from pathology_relay.parser.ocr import OcrEngine
from pathology_relay.parser.pdf_parser import OcrLike

logger = logging.getLogger(__name__)


def parse_image(
    path: str | Path,
    *,
    ocr: bool = True,
    ocr_engine: OcrLike | None = None,
    ocr_lang: str = "ch",
) -> dict[str, Any]:
    from PIL import Image

    path = Path(path)
    image = Image.open(path).convert("RGB")
    page = {
        "page": 1,
        "width": float(image.width),
        "height": float(image.height),
        "rotation": 0,
        "parser": "ocr",
        "failure_reason": None,
        "native_character_count": 0,
        "image_area_ratio": 1.0,
    }
    if not ocr:
        page["parser"] = "failed"
        page["failure_reason"] = "ocr_disabled"
        return _result(path.name, page, [])
    engine = ocr_engine if ocr_engine is not None else OcrEngine(lang=ocr_lang)
    if not getattr(engine, "available", True):
        page["parser"] = "failed"
        page["failure_reason"] = f"ocr_unavailable: {getattr(engine, 'unavailable_reason', None)}"
        return _result(path.name, page, [])
    try:
        recognized = engine.recognize(image)
    except Exception as exc:
        logger.exception("image OCR failed")
        page["parser"] = "failed"
        page["failure_reason"] = f"ocr_failed: {type(exc).__name__}: {exc}"
        return _result(path.name, page, [])
    blocks = []
    for item in recognized:
        text = (item.get("text") or "").strip()
        bbox = item.get("bbox")
        if not text or not isinstance(bbox, list) or len(bbox) != 4:
            continue
        blocks.append(
            {
                "block_id": f"p1-b{len(blocks):04d}",
                "page": 1,
                "text": text,
                "bbox": bbox,
                "source": "ocr",
                "confidence": item.get("confidence"),
            }
        )
    if not blocks:
        page["parser"] = "failed"
        page["failure_reason"] = "ocr_returned_no_text"
    return _result(path.name, page, blocks)


def _result(name: str, page: dict[str, Any], blocks: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "source_name": name,
        "asset_type": "image",
        "page_count": 1,
        "pages": [page],
        "blocks": blocks,
    }
