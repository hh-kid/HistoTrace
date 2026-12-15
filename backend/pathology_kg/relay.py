"""Adapt selected Phase 1.2 extraction results to the case evidence graph."""

from __future__ import annotations

import re
from math import isfinite

from . import build_graph, trace_slide
from .graph import BLOCK_SAMPLE, REPORT_SAMPLE, SLIDE_BLOCK, stable_id
from .handover import (
    LEGACY_PROFILE, REQUIRED_FIELDS, SUGGESTED_HEADERS, ReviewedMapping,
    inferred_header_field, mapped_fields, proposed_handover_mappings,
)
from .model import digest
from .ontology_builder import ALGORITHM_VERSION
from .standards import FHIR_VERSION, STANDARD_ALIGNMENT_VERSION, standard_reference

LABEL_CONFIDENCE_FLOOR = 0.55
CELL = re.compile(r"[A-Z]{1,3}([1-9][0-9]{0,4}|100000)")
PAIR = re.compile(r"样本\s*([A-Za-z0-9-]+)\s*对应蜡块\s*([A-Za-z0-9-]+)")
ROLE_FIELDS = {
    "report": ("institution", "pathology_id", "sample_id"),
    "requisition": ("institution", "pathology_id", "sample_id", "block_id"),
    "handover": ("institution", "pathology_id", "block_id", "slide_id"),
    "label": ("institution", "pathology_id", "slide_id"),
}
ROLE_TYPES = {
    "report": "pathology_report", "requisition": "block_registry",
    "handover": "slide_handoff", "label": "slide_label",
}
FIELD_MAPS = {
    "report": {"report_document_id": "report_no", "sample_id": "sample_no"},
    "requisition": {"sample_id": "sample_no", "block_id": "block_no"},
    "handover": {"slide_id": "slide_no", "block_id": "block_no",
                 "block_issuer": "block_org", "block_accession": "block_scope", "transfer_ref": "transfer_ref"},
    "label": {"slide_id": "slide_no"},
}


def locator(role, candidate):
    if role == "handover":
        match = CELL.fullmatch(candidate.get("cell_range") or "")
        sheet = candidate.get("sheet")
        if match and sheet and 1 <= int(match[1]) <= 100000:
            return {"kind": "table_row", "sheet": sheet, "row": int(match[1])}
    elif role in {"report", "requisition"}:
        page = candidate.get("page")
        if type(page) is int and page >= 1:
            return {"kind": "pdf_page", "page": page}
    return {"kind": "file"}


def observations(asset):
    role = asset["role"]
    analysis = asset["analysis"]
    fields = analysis.get("fields") or {}
    result = {}
    for field in ROLE_FIELDS[role]:
        candidates = (fields.get(field) or {}).get("candidates") or []
        result[field] = [
            {
                "value": item["value"].strip(),
                "status": item.get("extraction_status"),
                "confidence": item.get("confidence"),
                "bbox_xywh_normalized": normalized_box(item.get("bbox")),
                "evidence_text": item.get("evidence_text"),
                "cell": item.get("cell_range"),
                "ref": {"document_id": asset["document_id"], "version": asset["version"],
                        "locator": locator(role, item)},
            }
            for item in candidates
            if isinstance(item.get("value"), str) and item["value"].strip() and "\x00" not in item["value"]
        ]
    return result


def normalized_box(box):
    if isinstance(box, list) and len(box) == 4 and all(
        type(value) in (int, float) and isfinite(value) and 0 <= value <= 1 for value in box
    ):
        x, y, width, height = box
        if width > 0 and height > 0 and x + width <= 1.00001 and y + height <= 1.00001:
            return box
    return None


def verified_fields(items, role):
    result = {}
    for field, candidates in items.items():
        evidence = [c for c in candidates if c["status"] == "evidence_checked"]
        if len(evidence) != 1 or any(c["status"] == "conflict" for c in candidates):
            continue
        candidate = evidence[0]
        score = candidate["confidence"]
        if role == "label" and (type(score) not in (float, int) or not LABEL_CONFIDENCE_FLOOR <= score <= 1):
            continue
        result[field] = candidate
    return result


def institution_key(value):
    value = " ".join(value.split())
    return value.removesuffix("病理科").strip() or value


def issuer_scope(fields):
    if "institution" not in fields or "pathology_id" not in fields:
        return None
    return institution_key(fields["institution"]["value"]), fields["pathology_id"]["value"]


def shared_location(fields, required):
    if not all(field in fields for field in required):
        return None
    location = fields[required[0]]["ref"]["locator"]
    if location["kind"] == "file" or any(fields[key]["ref"]["locator"] != location for key in required):
        return None
    return location


def record(asset, scope, location, fields, field_evidence):
    result = {
        "document_id": asset["document_id"], "version": asset["version"], "source_org": asset["source_org"],
        "scope": scope[1] if scope else None, "locator": location, "fields": fields,
        "template": asset["role"], "kind": ROLE_TYPES[asset["role"]],
        "field_evidence": field_evidence,
    }
    if scope and scope[0]:
        result["issuing_org"] = scope[0]
    return result


def build_relay_graph(case_id, assets, verification=None, mapping=None):
    """Use an authorized, version-pinned selection from the existing verification route."""
    mapping = mapping or ReviewedMapping()
    assets = {asset["role"]: asset for asset in sorted(assets, key=lambda item: item["role"])}
    observed = {role: observations(asset) for role, asset in assets.items()}
    checked = {
        role: verified_fields(items, role) if assets[role]["analysis"].get("status") == "completed" else {}
        for role, items in observed.items()
    }
    scopes = {role: issuer_scope(fields) for role, fields in checked.items()}
    records, findings = [], []
    label = checked.get("label", {})
    label_observed = observed.get("label", {}).get("slide_id", [])
    label_scope = scopes.get("label")
    label_number = label.get("slide_id")
    label_org = label.get("institution", {}).get("value")
    if "label" in assets:
        primary = label_number or (label_observed[0] if len(label_observed) == 1 else None)
        records.append(record(
            assets["label"], label_scope if label_number and label_scope else (label_org, None),
            {"kind": "file"}, {"slide_id": primary["value"] if primary else None},
            {key: items for key, items in observed["label"].items() if items},
        ))

    def finding(reason, *roles, status="needs_review", extra=(), anchor=None, relation=None):
        evidence = [
            {"role": role, "field": field, **item}
            for role in roles for field, candidates in observed.get(role, {}).items() for item in candidates
        ]
        findings.append({"status": status, "reason": reason, "roles": list(roles), "evidence": [*extra, *evidence],
                         "anchor": anchor, "relation": relation})

    if "label" in assets and not label_number:
        finding("label_number_unconfirmed", "label")

    for role in ("report", "requisition"):
        if role not in assets:
            finding("source_not_selected", role)
            continue
        fields = checked[role]
        location = shared_location(fields, ROLE_FIELDS[role])
        scope = scopes[role]
        if not location or not scope:
            finding("missing_unambiguous_page_evidence", role)
            continue
        sample = fields["sample_id"]["value"]
        if role == "report":
            # A pathology accession is a namespace, not the identity of a report file.
            data = {"report_document_id": assets[role]["document_id"], "sample_id": sample}
        else:
            block = fields["block_id"]["value"]
            matches = PAIR.findall(fields["block_id"]["evidence_text"] or "")
            if (sample, block) not in matches:
                finding("explicit_sample_block_pair_missing", role)
                continue
            data = {"sample_id": sample, "block_id": block}
        records.append(record(assets[role], scope, location, data, fields))

    handover_asset = assets.get("handover")
    explicit_rows = []
    if handover_asset and handover_asset["analysis"].get("status") == "completed":
        explicit_rows = handover_asset["analysis"].get("kg_handover_rows") or []
    if "handover" not in assets:
        finding("source_not_selected", "handover")
    elif explicit_rows and mapping.version != LEGACY_PROFILE:
        link_cross_handover(handover_asset, explicit_rows, label_number, label_scope, records, finding, mapping.headers)
    elif explicit_rows:
        finding("cross_issuer_mapping_required", "handover", "label")
    else:
        handover = checked["handover"]
        location = shared_location(handover, ROLE_FIELDS["handover"])
        scope = scopes["handover"]
        upstream = [role for role in ("report", "requisition") if scopes.get(role)]
        if scope and any(scopes[role] != scope for role in upstream):
            finding("handover_scope_conflict", "handover", *upstream, status="conflict")
        elif not location or not scope:
            finding("missing_unambiguous_handover_row", "handover")
        else:
            slide = handover["slide_id"]["value"]
            if label_number and label_number["value"] != slide:
                finding("label_number_conflict", "handover", "label", status="conflict")
            elif not label_number or label_scope != scope:
                finding("label_issuer_scope_unconfirmed", "handover", "label")
            else:
                records.append(record(assets["handover"], scope, location, {
                    "slide_id": slide, "block_id": handover["block_id"]["value"],
                    "block_issuer": scope[0], "block_accession": scope[1],
                }, handover))

    mappings = {
        "version": mapping.version, "status": "approved",
        "templates": [{"source_org": org, "template": role, "fields": FIELD_MAPS[role]}
                      for org, role in sorted({(r["source_org"], r["template"]) for r in records})],
    }
    graph = build_graph({"case_id": case_id, "records": records}, mappings)
    graph["versions"]["standard"] = {
        "system": "HL7 FHIR",
        "version": FHIR_VERSION,
        "alignment_version": STANDARD_ALIGNMENT_VERSION,
    }
    graph["versions"]["ontology_candidate_algorithm"] = ALGORITHM_VERSION
    graph["versions"]["ontology_update_policy"] = "administrator_review_required"
    graph["versions"]["handover_mapping_sha256"] = mapping.fingerprint
    graph["versions"]["relay_input_sha256"] = digest(assets)
    graph["versions"]["selected_extractions"] = [
        {"role": role, "document_id": asset["document_id"], "version": asset["version"],
         "sha256": asset.get("sha256"), "analyzed_at": asset.get("analyzed_at"),
         "pipeline_version": asset["analysis"].get("pipeline_version")}
        for role, asset in sorted(assets.items())
    ]
    if handover_asset:
        reference = {"document_id": handover_asset["document_id"], "version": handover_asset["version"]}
        graph["mapping_candidates"] = proposed_handover_mappings(explicit_rows, reference, mapping)
    else:
        graph["mapping_candidates"] = []
    check_upstream_links(graph, finding)
    slides = {node["id"]: node for node in graph["nodes"] if node["kind"] == "slide"}
    anchor = next(iter(slides), None)
    for item in findings:
        item["id"] = stable_id(case_id, item["reason"], item["roles"], item["evidence"])
        if item["anchor"] is None and {"handover", "label"}.intersection(item["roles"]):
            item.update(anchor=anchor, relation=SLIDE_BLOCK)
        if item["anchor"]:
            graph["findings"].append(item)
    graph["relay_findings"] = findings
    for edge in graph["edges"]:
        edge["standard"] = standard_reference("relations", edge["relation"])
        if edge["relation"] == SLIDE_BLOCK:
            edge["evidence"].extend(slides[edge["source"]].get("observations", []))
    for node in graph["nodes"]:
        node["standard"] = standard_reference("nodes", node["kind"])
        if node["kind"] == "report":
            node["document_id"] = node["number"]
            node["display_number"] = node["scope"]
    graph["traces"] = [trace_slide(graph, node["id"]) for node in graph["nodes"] if node["kind"] == "slide"]
    for item in graph["mapping_candidates"]:
        item["standard"] = standard_reference("fields", item["suggested_field"])
    if verification is not None:
        graph["document_verification"] = {
            "status": verification["verification_status"], "reason": verification.get("reason"),
        }
    return graph


def check_upstream_links(graph, finding):
    """Locate disagreements at the hop where the chosen original stops matching."""
    for transfer in graph["edges"]:
        if transfer["relation"] != SLIDE_BLOCK or transfer["status"] != "confirmed":
            continue
        requisitions = [edge for edge in graph["edges"] if edge["relation"] == BLOCK_SAMPLE]
        matched = [edge for edge in requisitions if edge["source"] == transfer["target"]]
        if not matched and requisitions:
            finding("origin_requisition_mismatch", "handover", "requisition", status="conflict",
                    extra=transfer["evidence"], anchor=transfer["target"], relation=BLOCK_SAMPLE)
        reports = [edge for edge in graph["edges"] if edge["relation"] == REPORT_SAMPLE]
        for requisition in matched:
            sample_id = requisition["target"]
            if reports and not any(edge["target"] == sample_id for edge in reports):
                finding("origin_report_sample_mismatch", "requisition", "report", status="conflict",
                        anchor=sample_id, relation=REPORT_SAMPLE)


def link_cross_handover(asset, rows, label, label_scope, records, finding, vocabulary):
    """Confirm only an explicit row naming both namespaces and the physical transfer."""
    evidence = []
    matches = []
    near_matches = []
    ambiguous = False
    unreviewed_conflict = False
    for row in rows:
        fields = mapped_fields(row, vocabulary)
        ref = {"document_id": asset["document_id"], "version": asset["version"], "locator": row["locator"]}
        evidence.append({"role": "handover", "ref": ref, "cells": row["cells"]})
        if not REQUIRED_FIELDS <= fields.keys() or any(
            len(fields[key]) != 1 or not fields[key][0]["value"] for key in REQUIRED_FIELDS
        ):
            if label and label_scope:
                ambiguous |= (
                    any(cell["value"] == label["value"] for cell in fields["receiving_slide"])
                    and any(cell["value"] and institution_key(cell["value"]) == label_scope[0]
                            for cell in fields["receiving_org"])
                    and any(cell["value"] == label_scope[1] for cell in fields["receiving_accession"])
                )
            continue
        values = {key: cells[0]["value"] for key, cells in fields.items()}
        receiving = (institution_key(values["receiving_org"]), values["receiving_accession"])
        if label and label_scope:
            differences = [field for field, expected, actual in zip(
                ("org", "accession", "slide"), (*label_scope, label["value"]),
                (*receiving, values["receiving_slide"]),
            ) if expected != actual]
            if len(differences) == 1:
                near_matches.append((differences[0], evidence[-1]))
        if label and label_scope == receiving and label["value"] == values["receiving_slide"]:
            # An unreviewed alias can flag a discrepancy, but cannot establish an identity.
            if has_unreviewed_disagreement(row, vocabulary, values):
                unreviewed_conflict = True
                continue
            matches.append((row["locator"], values, fields))
    if unreviewed_conflict:
        finding("cross_handover_alias_conflict", "handover", "label", status="conflict", extra=evidence)
        return
    if not matches or ambiguous:
        if not ambiguous and near_matches and len({field for field, _ in near_matches}) == 1:
            field = near_matches[0][0]
            finding(f"cross_handover_receiving_{field}_unmatched", "handover", "label",
                    extra=[proof for _, proof in near_matches])
        else:
            finding("cross_handover_row_unconfirmed", "handover", "label", extra=evidence)
        return
    parents = {
        (institution_key(values["origin_org"]), values["origin_accession"], values["origin_block"])
        for _, values, _ in matches
    }
    if len(parents) != 1:
        finding("cross_handover_parent_conflict", "handover", "label", status="conflict", extra=evidence)
        return
    issuer, accession, block = parents.pop()
    for location, values, fields in matches:
        records.append(record(asset, label_scope, location, {
            "slide_id": label["value"], "block_id": block, "block_issuer": issuer,
            "block_accession": accession, "transfer_ref": values["transfer_ref"],
        }, fields))


def has_unreviewed_disagreement(row, vocabulary, values):
    for cell in row["cells"]:
        header, value = cell["header"], cell["value"]
        if header in vocabulary or not value:
            continue
        field = SUGGESTED_HEADERS.get(header) or inferred_header_field(header)
        if field is None:
            continue
        canonical = values[field]
        if field in {"origin_org", "receiving_org"}:
            value, canonical = institution_key(value), institution_key(canonical)
        if value != canonical:
            return True
    return False
