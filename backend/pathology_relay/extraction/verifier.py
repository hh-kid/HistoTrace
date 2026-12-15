"""Check model field candidates against parsed blocks. Coordinates come from blocks."""

from __future__ import annotations

import re
from typing import Any

FIELDS = (
    "institution",
    "pathology_id",
    "sample_id",
    "block_id",
    "slide_id",
    "report_date",
    "specimen_site",
    "diagnosis",
)
TCGA_BARCODE = re.compile(r"^TCGA-[A-Z0-9]{2}-[A-Z0-9]{4}(?:-[A-Z0-9]+)*$", re.I)


def verify_extraction(proposal: dict[str, Any], blocks: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {block["block_id"]: block for block in blocks}
    accepted: dict[str, dict[str, Any] | None] = {}
    rejected: list[dict[str, Any]] = []
    fields = proposal.get("fields") or {}
    if not isinstance(fields, dict):
        return {
            "fields": {name: None for name in FIELDS},
            "rejected": [{"field": "fields", "reason": "fields_not_object", "value": None}],
        }
    for name in FIELDS:
        raw_items = fields.get(name)
        if raw_items in (None, [], ""):
            accepted[name] = None
            continue
        if isinstance(raw_items, dict):
            raw_items = [raw_items]
        candidates = []
        for item in raw_items:
            checked = _check_item(name, item, by_id, blocks)
            if checked["accepted"]:
                candidates.append(checked["candidate"])
            else:
                rejected.append(checked["rejection"])
        if not candidates:
            accepted[name] = None
            continue
        statuses = {item["extraction_status"] for item in candidates}
        if len({_norm(item["value"]) for item in candidates}) > 1 and "conflict" not in statuses:
            for item in candidates:
                if item["extraction_status"] == "extracted":
                    item["extraction_status"] = "conflict"
        accepted[name] = {"candidates": candidates}
    return {"fields": accepted, "rejected": rejected}


def _check_item(field: str, item: Any, by_id: dict[str, dict], blocks: list[dict]) -> dict[str, Any]:
    if not isinstance(item, dict):
        return _reject(field, item, "malformed_candidate")
    value = item.get("value")
    evidence = item.get("evidence_text")
    if value is None or evidence is None or str(value).strip() == "":
        return _reject(field, item, "missing_value_or_evidence")
    value_text = str(value).strip()
    evidence_text = str(evidence).strip()
    if field in {"pathology_id", "sample_id", "block_id", "slide_id"} and TCGA_BARCODE.match(value_text):
        return _reject(field, item, "tcga_registry_id_is_not_an_internal_report_id")
    if _norm(evidence_text) not in _norm(value_text) and _norm(value_text) not in _norm(evidence_text):
        # The quoted evidence must support the value. Diagnosis may be longer than one line,
        # so the value can contain the evidence or the evidence can contain the value.
        return _reject(field, item, "value_not_supported_by_evidence_text")
    cited = [by_id[block_id] for block_id in item.get("block_ids") or [] if block_id in by_id]
    status = "extracted"
    if cited and _evidence_in_blocks(evidence_text, cited):
        used = cited
    else:
        used = _blocks_containing(evidence_text, blocks)
        if not used:
            return _reject(field, item, "evidence_not_in_parsed_text")
        status = "needs_human_review"
    pages = {block.get("page") for block in used}
    if len(pages) != 1:
        status = "needs_human_review"
    page = used[0].get("page")
    same_page = [block for block in used if block.get("page") == page]
    boxes = [block["bbox"] for block in same_page if block.get("bbox")]
    candidate = {
        "value": value_text,
        "page": page,
        "evidence_text": evidence_text,
        "bbox": _union_bbox(boxes) if boxes else None,
        "block_ids": [block["block_id"] for block in used],
        "extraction_status": status,
    }
    sheets = [block.get("sheet") for block in used if block.get("sheet")]
    cells = [block.get("cell_range") for block in used if block.get("cell_range")]
    if sheets:
        candidate["sheet"] = sheets[0] if len(set(sheets)) == 1 else ",".join(sheets)
        if len(set(sheets)) != 1:
            candidate["extraction_status"] = "needs_human_review"
    if cells:
        candidate["cell_range"] = ",".join(cells)
    return {"accepted": True, "candidate": candidate}


def _reject(field: str, item: Any, reason: str) -> dict[str, Any]:
    return {
        "accepted": False,
        "rejection": {
            "field": field,
            "reason": reason,
            "value": item.get("value") if isinstance(item, dict) else None,
        },
    }


def _evidence_in_blocks(evidence: str, blocks: list[dict]) -> bool:
    haystack = _norm("\n".join(block.get("text") or "" for block in blocks))
    return _norm(evidence) in haystack


def _blocks_containing(evidence: str, blocks: list[dict]) -> list[dict]:
    needle = _norm(evidence)
    if not needle:
        return []
    direct = [block for block in blocks if needle in _norm(block.get("text") or "")]
    if direct:
        return direct
    # Evidence may be joined from consecutive blocks on one page.
    ordered = sorted(blocks, key=_block_sort_key)
    for start in range(len(ordered)):
        acc = ""
        chosen = []
        for block in ordered[start : start + 8]:
            if chosen and block.get("page") != chosen[0].get("page"):
                break
            acc = _norm(acc + " " + (block.get("text") or ""))
            chosen.append(block)
            if needle in acc:
                return chosen
    return []


def _block_sort_key(block: dict) -> tuple:
    bbox = block.get("bbox") or [0, 0, 0, 0]
    return (block.get("page") or 0, bbox[1], bbox[0])


def _union_bbox(boxes: list[list[float]]) -> list[float]:
    x0 = min(box[0] for box in boxes)
    y0 = min(box[1] for box in boxes)
    x1 = max(box[0] + box[2] for box in boxes)
    y1 = max(box[1] + box[3] for box in boxes)
    return [round(x0, 6), round(y0, 6), round(x1 - x0, 6), round(y1 - y0, 6)]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()
