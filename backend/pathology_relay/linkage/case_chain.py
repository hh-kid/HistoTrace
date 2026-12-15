"""Link report, requisition, handover, and label evidence.

Only evidence-checked extracted fields can confirm a relationship. Design-answer files are not read.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

OCR_CONFIDENCE_FLOOR = 0.55
LINKAGE_RULE_VERSION = "source-evidence-linkage/2"


def link_documents(assets: list[dict[str, Any]], *, ocr_confidence_floor: float = OCR_CONFIDENCE_FLOOR) -> dict[str, Any]:
    by_role = {item["role"]: item for item in assets}
    if "handover" not in by_role:
        return {
            "verification_status": "insufficient_evidence",
            "supplement_status": "pending_supplement",
            "auto_confirm": False,
            "reason": "handover_missing",
            "relations": [],
            "algorithm_version": LINKAGE_RULE_VERSION,
            "note": "交接表不在当前材料里，证据链不能闭合。补回交接表后需要重新解析该文件再链接。",
        }
    relations = [
        _identity("report", "handover", "institution", by_role, "report_source_matches_handover"),
        _identity("report", "handover", "pathology_id", by_role, "report_pathology_matches_handover"),
        _identity("requisition", "handover", "block_id", by_role, "requisition_block_matches_handover"),
        _slide(by_role, ocr_confidence_floor),
    ]
    relations = [item for item in relations if item is not None]
    identity = [item for item in relations if item["field"] in {"institution", "pathology_id"}]
    block = next((item for item in relations if item["field"] == "block_id"), None)
    conflict = next((item for item in relations if item["verification_status"] == "conflict"), None)
    slide = next((item for item in relations if item["field"] == "slide_id"), None)
    slide_ok = bool(slide) and slide["verification_status"] == "verified"
    identity_ok = len(identity) == 2 and all(item["verification_status"] == "verified" for item in identity)
    if conflict:
        status = "conflict"
        reason = {
            "block_id": "block_values_disagree",
            "slide_id": "slide_values_disagree",
        }.get(conflict["field"], "source_disagrees")
        auto = False
    elif not identity_ok:
        status = "insufficient_evidence"
        reason = "identity_fields_missing"
        auto = False
    elif slide and slide["verification_status"] == "needs_review":
        status = "needs_review"
        reason = slide.get("reason") or "slide_not_confirmed"
        auto = False
    elif block is None or block["verification_status"] != "verified":
        status = "insufficient_evidence"
        reason = "requisition_missing" if "requisition" not in by_role else "block_link_missing"
        auto = False
    elif slide_ok:
        status = "verified"
        reason = None
        auto = True
    else:
        status = "insufficient_evidence"
        reason = "slide_link_missing"
        auto = False
    return {
        "verification_status": status,
        "supplement_status": None if status != "insufficient_evidence" else "pending_supplement",
        "auto_confirm": auto,
        "reason": reason,
        "relations": relations,
        "algorithm_version": LINKAGE_RULE_VERSION,
        "note": "关系只使用 evidence_checked 字段。needs_review 候选不参与自动确认。",
    }


def _identity(left: str, right: str, field: str, by_role: dict[str, dict], relation_type: str) -> dict[str, Any] | None:
    if left not in by_role or right not in by_role:
        return None
    left_items = _confirmed(by_role[left].get("fields"), field)
    right_items = _confirmed(by_role[right].get("fields"), field)
    left_values = {_norm(item["value"]) for item in left_items}
    right_values = {_norm(item["value"]) for item in right_items}
    ambiguous = len(left_values) > 1 or len(right_values) > 1
    if field == "institution":
        matched = (not ambiguous and bool(left_values and right_values)
                   and institution_names_match(next(iter(left_values)), next(iter(right_values))))
    else:
        matched = bool(left_values and right_values and left_values == right_values)
    if not left_values or not right_values:
        status = "unconfirmed"
    elif ambiguous:
        status = "needs_review"
    elif matched:
        status = "verified"
    else:
        status = "conflict"
    return {
        "relation_type": relation_type,
        "field": field,
        "verification_status": status,
        "evidence_source": "parsed_document",
        "evidence": _evidence(left, left_items) + _evidence(right, right_items),
        "reason": ("multiple_evidence_values" if status == "needs_review" else
                   "values_disagree" if status == "conflict" else None),
    }


def _slide(by_role: dict[str, dict], floor: float) -> dict[str, Any] | None:
    if "handover" not in by_role or "label" not in by_role:
        return None
    sheet_items = _confirmed(by_role["handover"].get("fields"), "slide_id")
    label_items = _confirmed(by_role["label"].get("fields"), "slide_id")
    weak = [item for item in label_items if below_ocr_confidence(item, floor)]
    strong = [item for item in label_items if item not in weak]
    sheet_values = {_norm(item["value"]) for item in sheet_items}
    strong_values = {_norm(item["value"]) for item in strong}
    if weak and not strong:
        status = "needs_review"
        reason = "low_confidence_label_ocr"
    elif sheet_values and strong_values and (len(sheet_values) > 1 or len(strong_values) > 1):
        status = "needs_review"
        reason = "multiple_evidence_values"
    elif sheet_values and strong_values and sheet_values == strong_values:
        status = "verified"
        reason = None
    elif sheet_values and strong_values:
        status = "conflict"
        reason = "slide_values_disagree"
    else:
        status = "unconfirmed"
        reason = "slide_link_missing"
    return {
        "relation_type": "handover_slide_matches_label",
        "field": "slide_id",
        "verification_status": status,
        "evidence_source": "parsed_document",
        "evidence": _evidence("handover", sheet_items) + _evidence("label", label_items),
        "reason": reason,
    }


def _confirmed(fields: dict | None, name: str) -> list[dict[str, Any]]:
    node = (fields or {}).get(name) or {}
    return [
        item
        for item in node.get("candidates") or []
        if item.get("extraction_status") == "evidence_checked" and str(item.get("value") or "").strip()
    ]


def below_ocr_confidence(item: dict[str, Any], floor: float = OCR_CONFIDENCE_FLOOR) -> bool:
    score = item.get("confidence")
    return isinstance(score, (int, float)) and float(score) < floor


def _evidence(role: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    located = []
    for item in items:
        located.append(
            {
                "role": role,
                "value": item.get("value"),
                "page": item.get("page"),
                "bbox": item.get("bbox"),
                "sheet": item.get("sheet"),
                "cell_range": item.get("cell_range"),
                "block_ids": item.get("block_ids"),
                "evidence_text": item.get("evidence_text"),
                "confidence": item.get("confidence"),
            }
        )
    return located


def institution_names_match(left: str, right: str) -> bool:
    left_key = _institution_key(left)
    right_key = _institution_key(right)
    return bool(left_key and right_key and left_key == right_key)


def _institution_key(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).casefold()
    normalized = re.sub(r"[\s\W_]+", "", normalized)
    # Department suffixes may be appended to the same issuing institution.
    # Strip only an exact trailing department label, never a containing name.
    department_suffixes = ("病理检验科", "病理实验室", "病理中心", "病理科", "病理部")
    for suffix in department_suffixes:
        if normalized.endswith(suffix):
            normalized = normalized[:-len(suffix)]
            break
    return normalized


def _norm(value: str) -> str:
    return " ".join(str(value or "").split())
