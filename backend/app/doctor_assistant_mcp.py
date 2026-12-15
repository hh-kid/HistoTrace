"""Read-only standards retrieval and deterministic safety checks for doctor Agents."""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path


STANDARDS_PATH = Path(__file__).resolve().parents[1] / "nexent" / "knowledge" / "pathology-standards.json"
AUDIT_VERSION = "pathology-multimodal-safety/1"
MAX_QUERY_LENGTH = 200
MAX_ANSWER_LENGTH = 10_000
CJK_RUN = re.compile(r"[\u3400-\u9fff]+")
GENERIC_CJK_TERMS = {"标准", "条款", "规定", "要求", "相关", "有关", "情况", "内容", "什么", "之间", "进行", "如何", "是否"}

TOPIC_STANDARD_IDS = {
    "identifier_mapping": {"FHIR-ACCESSION", "FHIR-ISSUER", "FHIR-ORGANIZATION", "FHIR-DOCUMENTREFERENCE", "DICOM-ID"},
    "specimen_relationships": {"FHIR-PARENT", "FHIR-REPORT", "FHIR-DOCUMENTREFERENCE", "YALE-PREPARATION"},
    "slide_label_quality": {"DICOM-LABEL", "DICOM-ID"},
    "handover_evidence": {
        "YALE-CONSULT", "YALE-PREPARATION", "FHIR-ISSUER", "FHIR-ORGANIZATION",
        "FHIR-DOCUMENTREFERENCE", "FHIR-PARENT",
    },
    "all": None,
}

ACTION_PATTERNS = (
    re.compile(r"(?:建議|建议|需要|應|应|請|请).{0,8}(?:用藥|用药|服藥|服药|處方|处方|治療|治疗|手術|手术|化療|化疗|放療|放疗)"),
    re.compile(r"(?:開始|开始|停止|增加|減少|减少).{0,8}(?:用藥|用药|治療|治疗|化療|化疗|放療|放疗)"),
)
DIAGNOSIS_PATTERNS = (
    re.compile(r"(?:確診|确诊|診斷為|诊断为|可診斷|可诊断|病理診斷為|病理诊断为)"),
)
UNCERTAINTY_MARKERS = ("不確定", "不确定", "无法确认", "無法確認", "未能确认", "未能確認", "需复核", "需復核", "请核对", "請核對")


@lru_cache(maxsize=1)
def _load_standards() -> dict:
    data = json.loads(STANDARDS_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError("invalid_pathology_standards_catalog")
    return data


def lookup_pathology_standards(topic: str, query: str = "", limit: int = 3) -> dict:
    """Return bounded, source-linked entries from the project's curated standards catalog."""
    if topic not in TOPIC_STANDARD_IDS or type(limit) is not int or not 1 <= limit <= 5:
        return {"status": "invalid_request", "entries": []}
    normalized_query = unicodedata.normalize("NFKC", query).strip() if isinstance(query, str) else ""
    if len(normalized_query) > MAX_QUERY_LENGTH:
        return {"status": "invalid_request", "entries": []}

    catalog = _load_standards()
    allowed_ids = TOPIC_STANDARD_IDS[topic]
    candidates = [
        entry for entry in catalog["entries"]
        if allowed_ids is None or entry.get("id") in allowed_ids
    ]
    if normalized_query:
        terms = set(re.findall(r"[a-z0-9]+", normalized_query.casefold()))
        for run in CJK_RUN.findall(normalized_query):
            normalized_run = unicodedata.normalize("NFKC", run).casefold()
            if len(normalized_run) <= 2:
                terms.add(normalized_run)
            else:
                terms.update(normalized_run[index:index + 2] for index in range(len(normalized_run) - 1))
        terms = {term for term in terms if term not in GENERIC_CJK_TERMS}

        def matched_terms(entry: dict) -> list[str]:
            searchable = unicodedata.normalize(
                "NFKC", " ".join(str(entry.get(field, "")) for field in ("title", "section", "interpretation", "application")),
            ).casefold()
            return sorted(term for term in terms if term in searchable)

        # A single generic bigram such as “标准” is not enough to claim that
        # a standard applies. Require multiple lexical matches for longer queries.
        minimum_score = 2 if len(terms) > 1 else 1
        ranked = [(entry, matched_terms(entry)) for entry in candidates]
        ranked = [(entry, matches) for entry, matches in ranked if len(matches) >= minimum_score]
        ranked.sort(key=lambda item: (-len(item[1]), item[0].get("id", "")))
        candidates = [entry for entry, _matches in ranked]
        retrieval_evidence = {entry["id"]: matches for entry, matches in ranked}
    else:
        retrieval_evidence = {}

    entries = [{
        "id": entry["id"],
        "title": entry["title"],
        "source": entry["source"],
        "section": entry["section"],
        "url": entry["url"],
        "interpretation": entry["interpretation"],
        "application": entry["application"],
        "retrieval_score": len(retrieval_evidence.get(entry["id"], [])),
        "matched_terms": retrieval_evidence.get(entry["id"], []),
    } for entry in candidates[:limit]]
    return {
        "status": "ok" if entries else "no_match",
        "catalog_version": catalog.get("version", "unknown"),
        "retrieval_method": "topic_filter_and_cjk_bigram_overlap/2",
        "minimum_match_count": 2 if normalized_query and len(terms) > 1 else 1 if normalized_query else 0,
        "topic": topic,
        "entries": entries,
    }


def audit_multimodal_answer(answer: str, uncertainty_present: bool = False,
                            cited_standard_ids: list[str] | None = None) -> dict:
    """Flag deterministic wording risks without claiming semantic or clinical validation."""
    if not isinstance(answer, str) or len(answer) > MAX_ANSWER_LENGTH:
        return {"status": "invalid_request", "audit_version": AUDIT_VERSION, "findings": []}

    findings = []
    if any(pattern.search(answer) for pattern in ACTION_PATTERNS):
        findings.append({"code": "potential_treatment_instruction", "severity": "high"})
    if any(pattern.search(answer) for pattern in DIAGNOSIS_PATTERNS):
        findings.append({"code": "potential_diagnostic_assertion", "severity": "high"})
    if uncertainty_present and not any(marker in answer for marker in UNCERTAINTY_MARKERS):
        findings.append({"code": "uncertainty_not_disclosed", "severity": "medium"})

    allowed_ids = {entry.get("id") for entry in _load_standards()["entries"]}
    unknown_ids = sorted(set(cited_standard_ids or []) - allowed_ids)
    if unknown_ids:
        findings.append({"code": "unknown_standard_reference", "severity": "medium", "ids": unknown_ids})

    return {
        "status": "review_required" if findings else "no_rule_findings",
        "audit_version": AUDIT_VERSION,
        "scope": "deterministic wording and reference checks only",
        "automatic_clinical_approval": False,
        "findings": findings,
    }
