"""Explainable, low-resource candidate ranking for unseen handover headers.

Scores are evidence points, not calibrated probabilities. The component only
proposes candidates. Publication remains an explicit administrator action.
"""

from __future__ import annotations

import re

from .standards import standard_reference


ALGORITHM_VERSION = "ontology-evidence-fusion/1.1"
ABSTAIN_SCORE = 55
ABSTAIN_MARGIN = 12

ORIGIN_FIELDS = {"origin_org", "origin_accession", "origin_block"}
RECEIVING_FIELDS = {"receiving_org", "receiving_accession", "receiving_slide"}


def method_descriptor() -> dict:
    return {
        "algorithm_version": ALGORITHM_VERSION,
        "method": "多视角弱监督证据融合与选择性弃权",
        "score_semantics": "evidence_points_not_probability",
        "minimum_support_score": ABSTAIN_SCORE,
        "minimum_candidate_margin": ABSTAIN_MARGIN,
        "evidence_views": [
            "已审核别名与本体字段匹配",
            "表头的角色词与实体词组合",
            "Excel 邻接单元格及结构上下文",
            "候选表头在符合交接结构的行中重复出现",
            "候选字段能否映射到 HL7 FHIR 元素",
            "互斥角色和实体类型的反证",
        ],
        "field_catalog": {field: label for field, label in FIELD_LABELS.items()},
        "publication_policy": "administrator_review_required",
        "automatic_mapping_publication": False,
    }

FIELD_LABELS = {
    "origin_org": "来源机构",
    "origin_accession": "原院病理号",
    "origin_block": "原院蜡块号",
    "receiving_org": "接收机构",
    "receiving_accession": "接收院病理号",
    "receiving_slide": "接收切片号",
    "transfer_ref": "交接凭证号",
}

ROLE_PATTERNS = {
    "origin_org": re.compile(r"原院|原始|原发|来源|送检|出具|origin|source|issuing", re.I),
    "origin_accession": re.compile(r"原院|原始|原发|来源|送检|出具|origin|source|issuing", re.I),
    "origin_block": re.compile(r"原院|原始|原发|来源|送检|origin|source", re.I),
    "receiving_org": re.compile(r"接收|受理|接诊|复核|二阅|receiv|accept|consult|review", re.I),
    "receiving_accession": re.compile(r"接收|受理|接诊|复核|二阅|receiv|accept|consult|review", re.I),
    "receiving_slide": re.compile(r"接收|受理|接诊|复核|二阅|receiv|accept|consult|review", re.I),
    "transfer_ref": re.compile(r"交接|移交|转交|transfer|handover", re.I),
}
SUBJECT_PATTERNS = {
    "origin_org": re.compile(r"机构|医院|科室|单位|hospital|institution|organization|lab", re.I),
    "origin_accession": re.compile(r"病理[号编]|登记[号编]|受理[号编]|流水|accession|pathology|case\s*(?:id|no)", re.I),
    "origin_block": re.compile(r"蜡块|石蜡块|组织块|block|paraffin", re.I),
    "receiving_org": re.compile(r"机构|医院|科室|单位|hospital|institution|organization|lab", re.I),
    "receiving_accession": re.compile(r"病理[号编]|登记[号编]|受理[号编]|流水|accession|pathology|case\s*(?:id|no)", re.I),
    "receiving_slide": re.compile(r"切片[号编]|玻片[号编]|slide|glass\s*slide|container", re.I),
    "transfer_ref": re.compile(r"交接单|移交单|转交单|单号|凭证号|handover|transfer|reference|ref\b", re.I),
}

CONTEXT_CUES = {
    "origin_org": re.compile(r"原院|送检|來源机构|來源醫院|originating|referring|sending\s+(?:lab|hospital)", re.I),
    "origin_accession": re.compile(r"原院|送检|来源|originating|referring|sending\s+(?:case|accession)", re.I),
    "origin_block": re.compile(r"石蜡|paraffin|蜡块|block\s*(?:id|no|number)", re.I),
    "receiving_org": re.compile(r"接收|复核|会诊|consult|receiving|reviewing\s+(?:lab|hospital)", re.I),
    "receiving_accession": re.compile(r"接收|复核|会诊|二阅|consult|receiving|review\s+(?:case|accession)", re.I),
    "receiving_slide": re.compile(r"接收|复核|会诊|二阅|consult|receiving|review\s+(?:slide|specimen)", re.I),
    "transfer_ref": re.compile(r"交接|移交|转交|transfer|handover", re.I),
}


def _candidate_score(field: str, header: str, contexts: list[str], row_support: int,
                     header_frequency: int, known_field: str | None) -> tuple[int, list[str], list[dict]]:
    signals: list[str] = []
    contributions: list[dict] = []
    score = 0
    if known_field == field:
        return 100, ["exact_alias_or_reviewed_mapping"], [
            {"signal": "exact_alias_or_reviewed_mapping", "points": 100},
        ]

    if (field == "origin_block" and header.casefold() == "block#"
            and any(re.search(r"paraffin|石蜡", context, re.I) for context in contexts)
            and not any(re.search(r"frozen|冰冻", context, re.I) for context in contexts)):
        score += 72
        signals.append("paraffin_container_context")
        contributions.append({"signal": "paraffin_container_context", "points": 72})

    role_match = bool(ROLE_PATTERNS[field].search(header))
    if field == "receiving_accession" and re.search(r"本次|本轮", header) and "复审" in header:
        role_match = True
    subject_match = bool(SUBJECT_PATTERNS[field].search(header))
    if role_match and subject_match:
        score += 68
        signals.append("header_role_and_subject_match")
        contributions.append({"signal": "header_role_and_subject_match", "points": 68})
    elif role_match or subject_match:
        score += 24
        signals.append("partial_header_semantic_match")
        contributions.append({"signal": "partial_header_semantic_match", "points": 24})

    matched_contexts = sum(
        1 for context in contexts if context and CONTEXT_CUES[field].search(context)
    )
    if matched_contexts:
        points = min(20, 10 + 2 * (matched_contexts - 1))
        score += points
        signals.append("structural_context_match")
        contributions.append({"signal": "structural_context_match", "points": points,
                              "supporting_context_count": matched_contexts})

    if header_frequency > 1:
        points = min(8, 2 * (header_frequency - 1))
        score += points
        signals.append("repeated_header_evidence")
        contributions.append({"signal": "repeated_header_evidence", "points": points,
                              "header_frequency": header_frequency})
    if row_support:
        score += 8
        signals.append("cooccurs_with_handover_schema")
        contributions.append({"signal": "cooccurs_with_handover_schema", "points": 8,
                              "supporting_row_count": row_support})
    if standard_reference("fields", field):
        score += 4
        signals.append("standard_field_alignment_available")
        contributions.append({"signal": "standard_field_alignment_available", "points": 4})

    # Positive-only scoring lets a generic header inherit support from unrelated
    # tokens. Apply penalties only when the header contains explicit competing
    # semantics, leaving genuinely sparse headers to abstain as before.
    role_targets = set()
    for candidate in ORIGIN_FIELDS:
        if ROLE_PATTERNS[candidate].search(header):
            role_targets.add("origin")
            break
    for candidate in RECEIVING_FIELDS:
        if ROLE_PATTERNS[candidate].search(header):
            role_targets.add("receiving")
            break
    has_origin_role = "origin" in role_targets
    has_receiving_role = "receiving" in role_targets
    if ((field in ORIGIN_FIELDS and has_receiving_role and not has_origin_role)
            or (field in RECEIVING_FIELDS and has_origin_role and not has_receiving_role)):
        score -= 32
        signals.append("explicit_role_contradiction")
        contributions.append({"signal": "explicit_role_contradiction", "points": -32})

    matching_subjects = {
        candidate for candidate, pattern in SUBJECT_PATTERNS.items()
        if pattern.search(header)
    }
    if matching_subjects and field not in matching_subjects:
        score -= 24
        signals.append("explicit_entity_type_contradiction")
        contributions.append({"signal": "explicit_entity_type_contradiction", "points": -24})
    return max(0, min(score, 100)), signals, contributions


def rank_header_mapping(header: str, contexts: list[str], *, row_support: int,
                        header_frequency: int, known_field: str | None = None) -> dict:
    """Fuse independent weak signals and abstain on low or ambiguous evidence."""
    ranked = []
    for field in FIELD_LABELS:
        score, signals, contributions = _candidate_score(
            field, header, contexts, row_support, header_frequency, known_field,
        )
        if score:
            ranked.append({
                "field": field,
                "label": FIELD_LABELS[field],
                "support_score": score,
                "signals": signals,
                "score_breakdown": contributions,
                "standard": standard_reference("fields", field),
            })
    ranked.sort(key=lambda item: (-item["support_score"], item["field"]))
    best = ranked[0] if ranked else None
    runner_up = ranked[1] if len(ranked) > 1 else None
    margin = best["support_score"] - runner_up["support_score"] if best and runner_up else (
        best["support_score"] if best else 0
    )

    if re.search(r"历史|既往|前次|上次|historical|previous|prior", header, re.I):
        decision, reason = "abstain", "historical_scope"
    elif best is None or best["support_score"] < ABSTAIN_SCORE:
        decision, reason = "abstain", "insufficient_independent_evidence"
    elif runner_up and margin < ABSTAIN_MARGIN:
        decision, reason = "abstain", "competing_fields_too_close"
    else:
        decision, reason = "human_review", "best_supported_candidate_requires_review"

    return {
        "algorithm_version": ALGORITHM_VERSION,
        "decision": decision,
        "decision_reason": reason,
        "support_score": best["support_score"] if best else 0,
        "support_margin": margin,
        "score_semantics": "evidence_points_not_probability",
        "requires_human_review": True,
        "ranked_candidates": ranked[:3],
    }

