"""Compare fields across simulated handover documents. Conflict blocks auto-confirm."""

from __future__ import annotations

from typing import Any


def compare_transfer(assets: list[dict[str, Any]]) -> dict[str, Any]:
    by_role = {item["role"]: item for item in assets}
    relations = [
        _pair(by_role, "report", "requisition", "institution", "report_institution_matches_requisition"),
        _pair(by_role, "report", "requisition", "pathology_id", "report_pathology_matches_requisition"),
        _pair(by_role, "report", "requisition", "sample_id", "report_sample_matches_requisition"),
        _pair(by_role, "requisition", "handover", "block_id", "requisition_block_matches_handover"),
        _pair(by_role, "report", "handover", "institution", "report_source_matches_handover"),
        _pair(by_role, "report", "handover", "pathology_id", "report_pathology_matches_handover"),
        _pair(by_role, "handover", "label", "slide_id", "handover_slide_matches_label"),
    ]
    relations = [item for item in relations if item is not None]
    identity = [
        item
        for item in relations
        if item["relation_type"] in {"report_source_matches_handover", "report_pathology_matches_handover"}
    ]
    conflict = any(item["verification_status"] == "conflict" for item in identity)
    confirmed = bool(identity) and all(item["verification_status"] == "verified" for item in identity)
    return {
        "relations": relations,
        "auto_confirm": confirmed and not conflict,
        "source_conflict": conflict,
        "note": (
            "Source institution or pathology id disagrees. Do not auto-confirm this handover."
            if conflict
            else "Only document fields that agree are marked verified. This is not a hospital system record."
        ),
    }


def _pair(by_role: dict[str, dict], left: str, right: str, field: str, relation_type: str) -> dict[str, Any] | None:
    if left not in by_role or right not in by_role:
        return None
    left_values = _values(by_role[left].get("fields"), field)
    right_values = _values(by_role[right].get("fields"), field)
    if not left_values or not right_values:
        status = "unconfirmed"
    elif left_values == right_values:
        status = "verified"
    else:
        status = "conflict"
    return {
        "source_entity": {"type": left, "role": left},
        "target_entity": {"type": right, "role": right},
        "relation_type": relation_type,
        "field": field,
        "evidence_source": "document_text",
        "evidence_reference": f"{left}.{field}={sorted(left_values)}; {right}.{field}={sorted(right_values)}",
        "verification_status": status,
        "note": None if status != "conflict" else "Values disagree, so this link is not confirmed.",
    }


def compare_handover_row(blocks: list[dict[str, Any]], report_fields: dict | None) -> dict[str, Any]:
    """Compare the detail sheet's row 7 with report fields. This uses cell text, not the model field list."""
    cells = {
        block.get("cell_range"): block
        for block in blocks
        if block.get("sheet") == "明细" and str(block.get("cell_range") or "").endswith("7")
    }
    source = (cells.get("B7") or {}).get("text")
    pathology = (cells.get("D7") or {}).get("text")
    report_sources = _values(report_fields, "institution")
    report_pathology = _values(report_fields, "pathology_id")
    source_ok = bool(source) and any(source in item or item in source for item in report_sources)
    pathology_ok = bool(pathology) and pathology in report_pathology
    if source and pathology and source_ok and pathology_ok:
        status = "verified"
    elif source and pathology and (not source_ok or not pathology_ok):
        status = "conflict"
    else:
        status = "unconfirmed"
    return {
        "relation_type": "handover_row7_versus_report",
        "evidence_source": "native_xlsx",
        "evidence_reference": "明细!B7,D7",
        "source_institution": source,
        "pathology_id": pathology,
        "block_id": (cells.get("F7") or {}).get("text"),
        "slide_id": (cells.get("H7") or {}).get("text"),
        "verification_status": status,
        "auto_confirm": status == "verified",
        "note": "This comparison uses parsed cells. It is separate from the model field list.",
    }


def _values(fields: dict | None, name: str) -> set[str]:
    node = (fields or {}).get(name) or {}
    values = set()
    for item in node.get("candidates") or []:
        value = str(item.get("value") or "").strip()
        if value:
            values.add(value)
    return values
