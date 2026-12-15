"""Field-type checks. A string being present in the PDF is not enough to confirm its type."""

from __future__ import annotations

import re
from typing import Any

from pathology_relay.extraction.rules import UUID_RE
from pathology_relay.extraction.verifier import FIELDS, TCGA_BARCODE

SHORT_ID = re.compile(r"^[A-Za-z]$")
BLOCK_TOKEN = re.compile(r"^[A-Z]\d{1,2}$")
BLOCK_ID_AS_VALUE = re.compile(r"^p\d+-b\d+$", re.I)
GENERIC_SITE = {"breast", "乳腺", "乳房"}
REPORT_DATE_LABEL = re.compile(r"(?:报告日期|Report\s*Date|Date\s*(?:of\s*)?Report|Date\s*Reported)")
COLLECTION_LABEL = re.compile(
    r"(?:取材日期|送检日期|采样日期|Date\s*(?:Obtained|Received|Collected)|Procedure\s*Date)"
)
PATHOLOGY_LABEL = re.compile(r"(?:病理号|病理编号|Pathology\s*(?:No\.?|Number)|Accession)")
SLIDE_LABEL = re.compile(r"(?:切片号|切片编号|切片|Slide\s*(?:ID|No\.?)|\bslide\b)", re.I)
SINGLE_VALUE_FIELDS = {"pathology_id", "slide_id", "report_date", "institution"}
BLOCK_LABEL = re.compile(r"(?i)cassette|蜡块|block(?:\s*key)?")
SITE_LABEL = re.compile(r"(?:取材部位|标本部位|Specimen\s*site|specimen site|SPECIMEN\s*:)")
SPECIMEN_LINE = re.compile(r"(?m)^[A-Z]\s*[:：]")
DIAGNOSIS_MARK = re.compile(r"(?i)diagnos|癌|carcinoma|sarcoma|lymphoma|melanoma")
MEASUREMENT = re.compile(r"^[\d][\d\.\s]*([xX×]\s*[\d\.\s]+)+(cm|mm)?\.?$")


def apply_semantics(fields: dict[str, Any] | None, blocks: list[dict[str, Any]]) -> dict[str, Any]:
    """Downgrade candidates that lack a title or section for their field type."""
    by_id = {block.get("block_id"): block for block in blocks}
    output: dict[str, Any] = {}
    for name in FIELDS:
        node = (fields or {}).get(name)
        candidates = list((node or {}).get("candidates") or [])
        checked = []
        for item in candidates:
            updated = dict(item)
            reason = _reason(name, updated, by_id, blocks)
            if reason:
                updated["extraction_status"] = "needs_review"
                updated["semantic_reason"] = reason
            elif updated.get("extraction_status") in {None, "extracted", "needs_human_review", "conflict"}:
                # The evidence verifier marks every multi-value field as conflict.
                # Hybrid keeps multiple blocks, sites, and diagnosis sentences.
                updated["extraction_status"] = "evidence_checked"
                updated["semantic_reason"] = None
            checked.append(updated)
        confirmed = [item for item in checked if item.get("extraction_status") == "evidence_checked"]
        if name in SINGLE_VALUE_FIELDS and _incompatible(name, confirmed):
            for item in checked:
                if item.get("extraction_status") == "evidence_checked":
                    item["extraction_status"] = "conflict"
                    item["semantic_reason"] = item.get("semantic_reason") or "multiple_values"
        output[name] = {"candidates": checked} if checked else None
    return output


def _reason(field: str, item: dict[str, Any], by_id: dict, blocks: list[dict]) -> str | None:
    value = str(item.get("value") or "").strip()
    context = _context_text(item, by_id, blocks)
    if field in {"pathology_id", "sample_id", "block_id", "slide_id"} and TCGA_BARCODE.match(value):
        return "tcga_registry_id_is_not_an_internal_report_id"
    if field == "slide_id" and UUID_RE.fullmatch(value):
        return "header_uuid_is_not_a_slide_id"
    if field in {"sample_id", "block_id", "slide_id", "pathology_id"} and SHORT_ID.fullmatch(value):
        return "short_token_without_field_context"
    if field == "block_id" and BLOCK_TOKEN.fullmatch(value) and not _block_context(value, context):
        return "short_token_without_field_context"
    if field == "pathology_id" and (UUID_RE.fullmatch(value) or not PATHOLOGY_LABEL.search(context)):
        return "missing_field_label"
    if field == "slide_id" and not SLIDE_LABEL.search(context) and not re.search(r"切片号\s*" + re.escape(value), context):
        return "missing_field_label"
    if field == "sample_id" and not re.search(r"(?:样本编号|样本号|Sample\s*(?:ID|No\.?)|样本\s*" + re.escape(value) + r")", context):
        return "missing_field_label"
    if field == "report_date":
        if COLLECTION_LABEL.search(context) and not REPORT_DATE_LABEL.search(context):
            return "collection_date_is_not_report_date"
        if not REPORT_DATE_LABEL.search(context):
            return "missing_field_label"
    if field == "specimen_site" and not (SITE_LABEL.search(context) or SPECIMEN_LINE.search(context)):
        return "missing_field_label"
    if field == "specimen_site" and _norm(value) in GENERIC_SITE and not SITE_LABEL.search(context):
        return "missing_field_label"
    if field == "diagnosis" and (
        BLOCK_ID_AS_VALUE.fullmatch(value) or len(value) < 4 or MEASUREMENT.match(value) or not DIAGNOSIS_MARK.search(value)
    ):
        return "diagnosis_value_is_not_a_diagnosis_sentence"
    return None


def _block_context(value: str, context: str) -> bool:
    if BLOCK_LABEL.search(context):
        return True
    return bool(re.search(rf"(?<![A-Z0-9]){re.escape(value)}\s*[:：]", context))


def _context_text(item: dict[str, Any], by_id: dict, blocks: list[dict]) -> str:
    cited = [by_id[block_id] for block_id in item.get("block_ids") or [] if block_id in by_id]
    if not cited:
        evidence = str(item.get("evidence_text") or "")
        cited = [block for block in blocks if evidence and evidence in str(block.get("text") or "")]
    texts = [str(block.get("text") or "") for block in cited]
    evidence = str(item.get("evidence_text") or "")
    if evidence and evidence not in "\n".join(texts):
        texts.append(evidence)
    label = str(item.get("label_text") or "")
    if label:
        texts.append(label)
    return "\n".join(texts)


def _incompatible(field: str, items: list[dict[str, Any]]) -> bool:
    values = [_norm(item["value"]) for item in items]
    unique = set(values)
    if len(unique) <= 1:
        return False
    if field == "institution":
        return not all(left in right or right in left for left in unique for right in unique)
    return True


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().casefold()
