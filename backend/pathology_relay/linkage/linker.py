"""GDC registration links. These are not cross-hospital handover records."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SLIDE_BARCODE = re.compile(
    r"^(TCGA-[A-Z0-9]{2}-[A-Z0-9]{4}-\d{2}[A-Z])-(\d{2})-(.+)$",
    re.I,
)
PORTION_BARCODE = re.compile(
    r"^(TCGA-[A-Z0-9]{2}-[A-Z0-9]{4}-\d{2}[A-Z])-(\d{2})$",
    re.I,
)


def find_links(report_file_id: str, metadata_dir: str | Path) -> dict[str, Any]:
    metadata = Path(metadata_dir)
    report_path = metadata / "reports" / f"{report_file_id}.json"
    if not report_path.exists():
        return {
            "report_file_id": report_file_id,
            "error": "report_metadata_missing",
            "relations": [],
            "association_summary": _empty_summary(),
        }
    report = json.loads(report_path.read_text(encoding="utf-8"))
    case_id = ((report.get("cases") or [{}])[0]).get("case_id")
    case_path = metadata / "cases" / f"{case_id}.json"
    if not case_path.exists():
        return {
            "report_file_id": report_file_id,
            "error": "case_metadata_missing",
            "relations": [],
            "association_summary": _empty_summary(),
        }
    case = json.loads(case_path.read_text(encoding="utf-8"))
    slides = []
    slide_dir = metadata / "slides"
    if slide_dir.exists():
        for path in sorted(slide_dir.glob("*.json")):
            hit = json.loads(path.read_text(encoding="utf-8"))
            hit_case = ((hit.get("cases") or [{}])[0]).get("case_id")
            if hit_case == case_id:
                slides.append(hit)
    result = build_links(report, case, slides)
    result["report_file_id"] = report_file_id
    return result


def build_links(report: dict[str, Any], case: dict[str, Any], slide_files: list[dict[str, Any]]) -> dict[str, Any]:
    relations: list[dict[str, Any]] = []
    warnings: list[str] = []
    file_case = (report.get("cases") or [{}])[0]
    report_entity = _entity("report_file", report.get("file_id"), report.get("file_name"))
    case_entity = _entity("case", case.get("case_id"), case.get("submitter_id"))
    relations.append(
        _relation(
            report_entity,
            case_entity,
            "report_registered_to_case",
            "gdc_registration",
            f"files.cases.case_id={file_case.get('case_id')}",
            "verified" if file_case.get("case_id") == case.get("case_id") else "conflict",
        )
    )
    associated_samples = [
        entity
        for entity in report.get("associated_entities") or []
        if entity.get("entity_type") == "sample"
    ]
    associated_ids = {entity.get("entity_submitter_id") for entity in associated_samples}
    for entity in associated_samples:
        relations.append(
            _relation(
                report_entity,
                _entity("sample", entity.get("entity_id"), entity.get("entity_submitter_id")),
                "report_associated_with_sample",
                "gdc_registration",
                "files.associated_entities[entity_type=sample]",
                "verified",
            )
        )
    samples = case.get("samples") or []
    token = _filename_token(report.get("file_name") or "")
    for sample in samples:
        uuid = sample.get("pathology_report_uuid")
        if not uuid:
            continue
        matches_name = bool(token) and token.lower() == str(uuid).lower()
        equals_file = str(uuid).lower() == str(report.get("file_id") or "").lower()
        status = "verified" if matches_name and sample.get("submitter_id") in associated_ids else "unconfirmed"
        if equals_file:
            warnings.append("pathology_report_uuid unexpectedly equals the GDC file_id")
        relations.append(
            _relation(
                _entity("sample", sample.get("sample_id"), sample.get("submitter_id")),
                report_entity,
                "sample_pathology_report_uuid_matches_filename",
                "gdc_registration",
                f"samples.pathology_report_uuid={uuid}; filename_token={token}; equals_file_id={equals_file}",
                status,
                note="pathology_report_uuid is the token in the PDF file name. It is not the GDC file UUID.",
            )
        )
        for portion in sample.get("portions") or []:
            portion_entity = _entity("gdc_portion", portion.get("portion_id"), portion.get("submitter_id"))
            relations.append(
                _relation(
                    _entity("sample", sample.get("sample_id"), sample.get("submitter_id")),
                    portion_entity,
                    "sample_has_gdc_portion",
                    "gdc_registration",
                    "cases.samples.portions",
                    "verified",
                    note="A GDC portion is a biospecimen registration record, not a hospital wax-block id.",
                )
            )
            portion_match = PORTION_BARCODE.match(portion.get("submitter_id") or "")
            for slide in portion.get("slides") or []:
                slide_match = SLIDE_BARCODE.match(slide.get("submitter_id") or "")
                barcode_conflict = bool(
                    portion_match and slide_match and portion_match.group(2).lower() != slide_match.group(2).lower()
                )
                relations.append(
                    _relation(
                        portion_entity,
                        _entity("gdc_slide", slide.get("slide_id"), slide.get("submitter_id")),
                        "gdc_portion_has_slide",
                        "gdc_registration",
                        "cases.samples.portions.slides",
                        "conflict" if barcode_conflict else "verified",
                        note=(
                            "The API nests this slide under the portion, but the slide barcode "
                            f"portion token {slide_match.group(2) if slide_match else None} does not match "
                            f"the portion submitter token {portion_match.group(2) if portion_match else None}."
                            if barcode_conflict
                            else None
                        ),
                    )
                )
    slide_index = {}
    for slide in _iter_slides(samples):
        if slide.get("submitter_id"):
            slide_index[slide["submitter_id"]] = slide
    for slide_file in slide_files:
        file_entity = _entity("slide_image_file", slide_file.get("file_id"), slide_file.get("file_name"))
        file_case = (slide_file.get("cases") or [{}])[0]
        file_samples = {
            sample.get("submitter_id")
            for sample in file_case.get("samples") or []
            if sample.get("submitter_id")
        }
        sample_overlap = associated_ids & file_samples
        slide_entity_hit = next(
            (
                entity
                for entity in slide_file.get("associated_entities") or []
                if entity.get("entity_type") == "slide"
            ),
            None,
        )
        if slide_entity_hit and slide_entity_hit.get("entity_submitter_id") in slide_index:
            biospec_slide = slide_index[slide_entity_hit["entity_submitter_id"]]
            uuid_match = str(slide_entity_hit.get("entity_id") or "").lower() == str(biospec_slide.get("slide_id") or "").lower()
            relations.append(
                _relation(
                    _entity("gdc_slide", biospec_slide.get("slide_id"), biospec_slide.get("submitter_id")),
                    file_entity,
                    "gdc_slide_has_image_file",
                    "gdc_registration",
                    "slide_image.associated_entities.entity_submitter_id matches biospecimen slide submitter_id"
                    + ("" if uuid_match else "; entity_id differs from slide_id"),
                    "verified",
                )
            )
        if sample_overlap:
            relations.append(
                _relation(
                    report_entity,
                    file_entity,
                    "report_to_slide_via_shared_sample",
                    "gdc_registration",
                    "shared sample submitter_id " + ",".join(sorted(sample_overlap)),
                    "unconfirmed",
                    note=(
                        "Same GDC sample has both the report file and this slide file. "
                        "That does not show the report text naming this slide, and it is not a wax-block or cross-hospital link."
                    ),
                )
            )
        elif file_case.get("case_id") == case.get("case_id"):
            relations.append(
                _relation(
                    report_entity,
                    file_entity,
                    "report_and_slide_share_case_only",
                    "gdc_registration",
                    f"case_id={case.get('case_id')}",
                    "unconfirmed",
                    note="Same case only. The report's associated sample does not match this slide file's sample.",
                )
            )
    summary = {
        "case_level": "verified" if any(item["relation_type"] == "report_registered_to_case" and item["verification_status"] == "verified" for item in relations) else "unconfirmed",
        "sample_level": "verified" if any(item["relation_type"] == "report_associated_with_sample" and item["verification_status"] == "verified" for item in relations) else "unconfirmed",
        "portion_level": _portion_summary(relations),
        "slide_level": "verified" if any(item["relation_type"] == "gdc_slide_has_image_file" and item["verification_status"] == "verified" for item in relations) else "unconfirmed",
        "report_text_to_specific_slide": "unconfirmed",
        "cross_hospital_transfer": "not_present_in_gdc",
        "hospital_wax_block": "not_present_in_gdc",
    }
    return {
        "case_id": case.get("case_id"),
        "case_submitter_id": case.get("submitter_id"),
        "relations": relations,
        "association_summary": summary,
        "warnings": warnings,
        "error": None,
    }


def _portion_summary(relations: list[dict[str, Any]]) -> str:
    portion_links = [item for item in relations if item["relation_type"] == "gdc_portion_has_slide"]
    if not portion_links:
        return "unconfirmed"
    if any(item["verification_status"] == "conflict" for item in portion_links):
        return "conflict"
    if all(item["verification_status"] == "verified" for item in portion_links):
        return "verified"
    return "unconfirmed"


def _iter_slides(samples: list[dict[str, Any]]):
    for sample in samples:
        for portion in sample.get("portions") or []:
            for slide in portion.get("slides") or []:
                yield slide


def _filename_token(file_name: str) -> str | None:
    stem = Path(file_name).stem
    if "." not in stem:
        return None
    return stem.split(".", 1)[1]


def _entity(kind: str, entity_id: str | None, submitter_id: str | None) -> dict[str, Any]:
    return {"type": kind, "id": entity_id, "submitter_id": submitter_id}


def _relation(
    source: dict[str, Any],
    target: dict[str, Any],
    relation_type: str,
    evidence_source: str,
    evidence_reference: str,
    verification_status: str,
    note: str | None = None,
) -> dict[str, Any]:
    return {
        "source_entity": source,
        "target_entity": target,
        "relation_type": relation_type,
        "evidence_source": evidence_source,
        "evidence_reference": evidence_reference,
        "verification_status": verification_status,
        "note": note,
    }


def _empty_summary() -> dict[str, str]:
    return {
        "case_level": "unconfirmed",
        "sample_level": "unconfirmed",
        "portion_level": "unconfirmed",
        "slide_level": "unconfirmed",
        "report_text_to_specific_slide": "unconfirmed",
        "cross_hospital_transfer": "not_present_in_gdc",
        "hospital_wax_block": "not_present_in_gdc",
    }
