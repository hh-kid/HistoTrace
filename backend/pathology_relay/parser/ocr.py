"""PaddleOCR wrapper. Native PDF text never receives a fabricated confidence."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


class OcrEngine:
    def __init__(self, lang: str = "en") -> None:
        self.lang = lang
        self._ocr = None
        self._mode = None
        self.unavailable_reason: str | None = None
        self._init_error: str | None = None

    @property
    def available(self) -> bool:
        if self._ocr is not None:
            return True
        if self._init_error is not None:
            return False
        try:
            from paddleocr import PaddleOCR

            # CPU is the reproducible default. lang="en" keeps the TCGA path; Chinese assets pass lang="ch".
            try:
                self._ocr = PaddleOCR(
                    lang=self.lang,
                    device="cpu",
                    use_doc_orientation_classify=False,
                    use_doc_unwarping=False,
                    use_textline_orientation=False,
                )
                self._mode = "v3"
            except TypeError:
                self._ocr = PaddleOCR(use_angle_cls=True, lang=self.lang, show_log=False)
                self._mode = "v2"
            logger.info("PaddleOCR initialized mode=%s", self._mode)
            return True
        except Exception as exc:
            self._init_error = f"{type(exc).__name__}: {exc}"
            self.unavailable_reason = self._init_error
            logger.error("PaddleOCR init failed: %s", self._init_error)
            return False

    def recognize(self, image) -> list[dict[str, Any]]:
        if not self.available:
            raise RuntimeError(self.unavailable_reason or "ocr_unavailable")
        array = _preprocess(image)
        height, width = int(array.shape[0]), int(array.shape[1])
        if self._mode == "v3":
            raw = self._ocr.predict(array)
        else:
            raw = self._ocr.ocr(array, cls=True)
        return _boxes_from_pixel_result(raw, width, height)


def _preprocess(image):
    import numpy as np

    array = np.array(image.convert("RGB"))
    try:
        import cv2

        gray = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
        if float(gray.std()) < 35:
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            gray = clahe.apply(gray)
            array = cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
    except Exception as exc:
        logger.warning("OCR preprocess skipped: %s", exc)
    return array


def _boxes_from_result(raw: Any) -> list[dict[str, Any]]:
    v2 = _parse_v2(raw)
    if v2:
        return v2
    return _parse_v3(raw)


def _parse_v2(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or not raw:
        return []
    lines = raw[0] if raw and isinstance(raw[0], list) else raw
    items = []
    for line in lines or []:
        if not isinstance(line, (list, tuple)) or len(line) < 2:
            continue
        box, rec = line[0], line[1]
        if not isinstance(rec, (list, tuple)) or not rec:
            continue
        text = str(rec[0])
        confidence = float(rec[1]) if len(rec) > 1 else None
        bbox = _quad_to_bbox(box)
        if bbox is None:
            continue
        items.append({"text": text, "confidence": confidence, "bbox": bbox})
    return items


def _parse_v3(raw: Any) -> list[dict[str, Any]]:
    items = []
    records = raw if isinstance(raw, list) else [raw]
    for record in records:
        payload = record
        if hasattr(record, "json"):
            payload = record.json
        if isinstance(payload, dict) and "res" in payload and isinstance(payload["res"], dict):
            payload = payload["res"]
        if not isinstance(payload, dict):
            continue
        texts = payload.get("rec_texts") or []
        scores = payload.get("rec_scores") or []
        polys = payload.get("rec_polys") or payload.get("dt_polys") or payload.get("rec_boxes") or []
        for index, text in enumerate(texts):
            poly = polys[index] if index < len(polys) else None
            score = scores[index] if index < len(scores) else None
            bbox = _quad_to_bbox(poly)
            if bbox is None or not str(text).strip():
                continue
            items.append({"text": str(text), "confidence": score, "bbox": bbox})
    return items


def _quad_to_bbox(poly: Any) -> list[float] | None:
    if poly is None:
        return None
    try:
        points = list(poly)
    except TypeError:
        return None
    xs: list[float] = []
    ys: list[float] = []
    if points and isinstance(points[0], (int, float)) and len(points) == 4:
        x0, y0, x1, y1 = points
        xs = [float(x0), float(x1)]
        ys = [float(y0), float(y1)]
    else:
        for point in points:
            if isinstance(point, (list, tuple)) and len(point) >= 2:
                xs.append(float(point[0]))
                ys.append(float(point[1]))
    if not xs or not ys:
        return None
    # Paddle boxes are pixel coordinates. The renderer and the image share
    # the displayed page, so dividing by the image size yields page-normalized
    # coordinates. Callers pass an array; we normalize here only when values
    # already look normalized. Pixel values are scaled by the recognizer wrapper.
    max_x = max(xs)
    max_y = max(ys)
    if max_x <= 1.5 and max_y <= 1.5:
        x = min(xs)
        y = min(ys)
        return [x, y, max(xs) - x, max(ys) - y]
    return None


def recognize_image_array(engine: OcrEngine, array) -> list[dict[str, Any]]:
    """Normalize pixel boxes using the array width and height."""
    height, width = array.shape[0], array.shape[1]
    if engine._mode == "v3":
        raw = engine._ocr.predict(array)
    else:
        raw = engine._ocr.ocr(array, cls=True)
    items = _boxes_from_pixel_result(raw, width, height)
    return items


def _boxes_from_pixel_result(raw: Any, width: int, height: int) -> list[dict[str, Any]]:
    parsed = _parse_v2(raw) or _parse_v3_pixels(raw, width, height)
    if parsed and parsed[0].get("bbox") and max(parsed[0]["bbox"]) <= 1.5:
        return parsed
    return _parse_v3_pixels(raw, width, height)


def _parse_v3_pixels(raw: Any, width: int, height: int) -> list[dict[str, Any]]:
    items = []
    records = raw if isinstance(raw, list) else [raw]
    for record in records:
        payload = record.json if hasattr(record, "json") else record
        if isinstance(payload, dict) and isinstance(payload.get("res"), dict):
            payload = payload["res"]
        if not isinstance(payload, dict):
            continue
        texts = payload.get("rec_texts") or []
        scores = payload.get("rec_scores") or []
        polys = payload.get("rec_polys") or payload.get("dt_polys") or payload.get("rec_boxes") or []
        for index, text in enumerate(texts):
            poly = polys[index] if index < len(polys) else None
            bbox = _pixel_quad(poly, width, height)
            if bbox is None or not str(text).strip():
                continue
            score = scores[index] if index < len(scores) else None
            items.append({"text": str(text), "confidence": score, "bbox": bbox})
    if items:
        return items
    # v2 pixel boxes
    if isinstance(raw, list) and raw:
        lines = raw[0] if isinstance(raw[0], list) else raw
        for line in lines or []:
            if not isinstance(line, (list, tuple)) or len(line) < 2:
                continue
            bbox = _pixel_quad(line[0], width, height)
            rec = line[1]
            if bbox is None or not isinstance(rec, (list, tuple)):
                continue
            items.append({"text": str(rec[0]), "confidence": rec[1] if len(rec) > 1 else None, "bbox": bbox})
    return items


def _pixel_quad(poly: Any, width: int, height: int) -> list[float] | None:
    if poly is None or width <= 0 or height <= 0:
        return None
    points = list(poly)
    xs: list[float] = []
    ys: list[float] = []
    if points and isinstance(points[0], (int, float)) and len(points) >= 4:
        xs = [float(points[0]), float(points[2])]
        ys = [float(points[1]), float(points[3])]
    else:
        for point in points:
            if isinstance(point, (list, tuple)) and len(point) >= 2:
                xs.append(float(point[0]))
                ys.append(float(point[1]))
    if not xs:
        return None
    x = min(xs) / width
    y = min(ys) / height
    w = (max(xs) - min(xs)) / width
    h = (max(ys) - min(ys)) / height
    return [x, y, w, h]
