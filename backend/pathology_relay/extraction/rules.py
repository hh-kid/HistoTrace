"""Labeled-field and spreadsheet rules. Values are copied from blocks, not invented."""

from __future__ import annotations

import re
from typing import Any

from pathology_relay.extraction.verifier import FIELDS, TCGA_BARCODE

UUID_RE = re.compile(
    r"\b[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\b"
)
LABELED = (
    (
        "pathology_id",
        re.compile(
            r"(?:病理号|病理编号|Pathology\s*(?:No\.?|Number)|Accession(?:\s*(?:No\.?|Number))?)"
            r"\s*[:：]\s*([A-Za-z0-9][A-Za-z0-9\-]{1,30})"
        ),
    ),
    (
        "sample_id",
        re.compile(r"(?:样本编号|样本号|Sample\s*(?:ID|No\.?))\s*[:：]\s*([A-Za-z0-9][A-Za-z0-9\-]{0,20})"),
    ),
    (
        "slide_id",
        re.compile(r"(?:切片号|切片编号|Slide\s*(?:ID|No\.?))\s*[:：]?\s*([A-Za-z][A-Za-z0-9\-]{1,20})"),
    ),
    (
        "report_date",
        re.compile(
            r"(?:报告日期|Report\s*Date|Date\s*(?:of\s*)?Report|Date\s*Reported)"
            r"\s*[:：]\s*([12]\d{3}[-/.年]\d{1,2}[-/.月]\d{1,2}日?|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})"
        ),
    ),
    (
        "institution",
        re.compile(r"(?:送检机构|来源机构|接收机构|Institution)\s*[:：]\s*(\S{1,30})"),
    ),
)
OCR_LABELS = {
    "pathology_id": re.compile(r"(?:病理号|病理编号|Pathology\s*(?:No\.?|Number)|Accession(?:\s*(?:No\.?|Number))?)[:：]?"),
    "slide_id": re.compile(r"(?:切片号|切片编号|Slide\s*(?:ID|No\.?))[:：]?"),
    "institution": re.compile(r"(?:送检机构|来源机构|接收机构|Institution)[:：]?"),
}
OCR_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{1,30}")
OCR_INSTITUTION = re.compile(r"[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9 ·()（）.-]{1,59}")
COLLECTION_DATE = re.compile(
    r"(?:取材日期|送检日期|采样日期|Date\s*(?:Obtained|Received|Collected)|Procedure\s*Date|Date\s*of\s*Procedure)\s*[:：]"
)
CASSETTE_LINE = re.compile(r"^([A-Z]\d{1,2})\s*[:：]\s*\S")
CASSETTE_PHRASE = re.compile(r"(?i)\b(?:submitted\s+in\s+)?cassettes?\s+([A-Z]\d{1,2})\b|蜡块\s*([A-Z0-9][A-Z0-9\-]{0,6})")
SAMPLE_BLOCK = re.compile(r"样本\s*([A-Za-z0-9\-]+)\s*对应蜡块\s*([A-Za-z0-9\-]+)")
INSTITUTION_LINE = re.compile(r"^([\u4e00-\u9fffA-Za-z]{1,12}(?:病理科|医院|院))$")
EXCEL_LABELS = {
    "来源机构": "institution",
    "送检机构": "institution",
    "医院": "institution",
    "原病理号": "pathology_id",
    "病理号": "pathology_id",
    "病理编号": "pathology_id",
    "蜡块": "block_id",
    "蜡块编号": "block_id",
    "接收切片": "slide_id",
    "切片号": "slide_id",
    "切片编号": "slide_id",
    "样本": "sample_id",
    "样本编号": "sample_id",
    "样本号": "sample_id",
}


def extract_rules(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    found: dict[str, list[dict[str, Any]]] = {name: [] for name in FIELDS}
    notes: list[dict[str, str]] = []
    if blocks and all(block.get("sheet") for block in blocks):
        _excel(blocks, found)
    else:
        _prose(blocks, found, notes)
    fields = {}
    for name in FIELDS:
        fields[name] = {"candidates": found[name]} if found[name] else None
    return {"fields": fields, "notes": notes, "origin": "rule"}


def _prose(blocks: list[dict[str, Any]], found: dict[str, list], notes: list[dict[str, str]]) -> None:
    ocr_blocks = [block for block in blocks if block.get("source") == "ocr" and block.get("bbox")]
    for block in blocks:
        text = str(block.get("text") or "").strip()
        if not text:
            continue
        if COLLECTION_DATE.search(text):
            notes.append(
                {
                    "field": "report_date",
                    "reason": "collection_or_receipt_date_is_not_report_date",
                    "evidence_text": text[:180],
                    "block_id": block.get("block_id"),
                }
            )
        for field, pattern in LABELED:
            for match in pattern.finditer(text):
                _add(found, field, match.group(1), text, [block])
        paired = SAMPLE_BLOCK.search(text)
        if paired:
            _add(found, "sample_id", paired.group(1), text, [block])
            _add(found, "block_id", paired.group(2), text, [block])
        institution = INSTITUTION_LINE.fullmatch(text)
        if institution:
            _add(found, "institution", institution.group(1), text, [block])
        cassette = CASSETTE_LINE.match(text)
        if cassette:
            _add(found, "block_id", cassette.group(1), text, [block])
        phrase = CASSETTE_PHRASE.search(text)
        if phrase:
            token = phrase.group(1) or phrase.group(2)
            _add(found, "block_id", token, text, [block])
    _split_ocr_labels(ocr_blocks, found)


def _split_ocr_labels(blocks: list[dict[str, Any]], found: dict[str, list]) -> None:
    for label in blocks:
        text = re.sub(r"\s*([:：])$", r"\1", str(label.get("text") or "").strip())
        field = next((key for key, pattern in OCR_LABELS.items() if pattern.fullmatch(text)), None)
        if field is None:
            continue
        x, y, width, height = label["bbox"]
        right = x + width
        neighbors = []
        for block in blocks:
            if block is label or block.get("page") != label.get("page"):
                continue
            vx, vy, _, vh = block["bbox"]
            overlap = min(y + height, vy + vh) - max(y, vy)
            gap = vx - right
            if 0 <= gap <= 4 * height and overlap >= 0.6 * max(height, vh):
                neighbors.append(block)
        if not neighbors:
            continue
        value_block = min(neighbors, key=lambda block: block["bbox"][0])
        value = value_block["text"].strip()
        pattern = OCR_INSTITUTION if field == "institution" else OCR_IDENTIFIER
        if pattern.fullmatch(value) and not any(p.fullmatch(value) for p in OCR_LABELS.values()):
            _add(found, field, value, f"{text}\n{value}", [value_block, label], label_text=text)


def _excel(blocks: list[dict[str, Any]], found: dict[str, list]) -> None:
    index: dict[tuple, dict] = {}
    for block in blocks:
        parts = _cell(block.get("cell_range"))
        if parts is None:
            continue
        col, row = parts
        index[(block.get("sheet"), row, col)] = block
    for (sheet, row, col), block in index.items():
        field = EXCEL_LABELS.get(str(block.get("text") or "").strip())
        if not field:
            continue
        value_block = index.get((sheet, row, col + 1))
        if value_block is None:
            continue
        value = str(value_block.get("text") or "").strip()
        if not value or value in EXCEL_LABELS:
            continue
        _add(found, field, value, value, [value_block], label_text=str(block.get("text") or "").strip())


def _add(
    found: dict[str, list],
    field: str,
    value: str,
    evidence: str,
    blocks: list[dict],
    label_text: str | None = None,
) -> None:
    value = value.strip().strip("。.")
    if not value or value.lower() in {"unknown", "null", "none", "n/a"}:
        return
    if UUID_RE.fullmatch(value) or TCGA_BARCODE.match(value):
        return
    existing = next((item for item in found[field] if _norm(item["value"]) == _norm(value)), None)
    if existing is not None:
        replaces_unlabeled_value = (
            label_text is not None
            and len(blocks) == 2
            and existing["label_text"] is None
            and existing["block_ids"] == [blocks[0].get("block_id")]
        )
        if not replaces_unlabeled_value:
            return
    page = blocks[0].get("page")
    boxes = [block.get("bbox") for block in blocks if block.get("bbox")]
    candidate = {
        "value": value,
        "page": page,
        "evidence_text": evidence.strip(),
        "bbox": blocks[0].get("bbox") if label_text else (boxes[0] if len(boxes) == 1 else None),
        "block_ids": [block["block_id"] for block in blocks if block.get("block_id")],
        "extraction_status": "evidence_checked",
        "origin": "rule",
        "sources": ["rule"],
        "semantic_reason": None,
        "confidence": _confidence(blocks),
        "label_text": label_text,
    }
    sheets = [block.get("sheet") for block in blocks if block.get("sheet")]
    cells = [block.get("cell_range") for block in blocks if block.get("cell_range")]
    if sheets:
        candidate["sheet"] = sheets[0]
    if cells:
        candidate["cell_range"] = ",".join(cells)
    if existing is not None:
        found[field][found[field].index(existing)] = candidate
    else:
        found[field].append(candidate)


def _confidence(blocks: list[dict]) -> float | None:
    scores = [block.get("confidence") for block in blocks if isinstance(block.get("confidence"), (int, float))]
    if not scores:
        return None
    return min(float(score) for score in scores)


def _cell(address: str | None) -> tuple[int, int] | None:
    match = re.fullmatch(r"([A-Z]+)(\d+)", address or "")
    if not match:
        return None
    col = 0
    for char in match.group(1):
        col = col * 26 + (ord(char) - 64)
    return col, int(match.group(2))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().casefold()
