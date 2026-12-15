"""Import the downloaded GDC cohort into the existing local development account."""

import argparse
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pymupdf
from sqlalchemy import select

from app.case_audit import record_case_audit
from app.cases import eligible_doctors
from app.db import SessionLocal
from app.document_storage import document_path
from app.models import Account, CaseDoctorGrant, CaseDocument, CaseDocumentVersion, CaseRecord, CaseSample, SampleEvidenceLink
from app.public_case_mcp import PUBLIC_DATA, PublicScope


PROJECTS = {"TCGA-BRCA": "乳腺癌", "TCGA-LUAD": "肺腺癌", "TCGA-COAD": "结肠腺癌"}


def identity(name):
    return uuid5(NAMESPACE_URL, "https://portal.gdc.cancer.gov/pathology-relay/" + name)


def read_json(path):
    return json.loads(path.read_bytes())


def safe_bytes(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Data file lies outside the dataset directory")
    return path.read_bytes()


def add_document(db, case, filename, role, media, payload, key, sample=None, anchors=()):
    document_id = identity(f"{case.id}/document/{key}")
    version_id = identity(f"{case.id}/version/{key}/1")
    digest = hashlib.sha256(payload).hexdigest()
    path = document_path(version_id)
    version = db.get(CaseDocumentVersion, version_id)
    if version is not None:
        document = db.get(CaseDocument, document_id)
        if version.sha256 != digest or version.document_id != document_id or document.case_id != case.id:
            raise ValueError(f"Conflicting existing asset {document_id}")
    else:
        db.add(CaseDocument(id=document_id, case_id=case.id, document_type=role, source_hospital="NCI GDC",
                            latest_version=1, sample_number=sample.sample_number if sample else None))
        db.flush()
        db.add(CaseDocumentVersion(id=version_id, document_id=document_id, version=1, filename=filename,
                                   media_type=media, size_bytes=len(payload), sha256=digest))
        db.flush()
        for locator in anchors:
            db.add(SampleEvidenceLink(sample_id=sample.id, version_id=version_id, locator=locator))
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Conflicting existing file {version_id}")
    if not path.exists():
        temp = path.with_suffix(".gdc-import")
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_bytes(payload)
        temp.replace(path)
    return {"document_id": document_id, "version": 1, "sha256": digest, "role": role}


def ensure_case(db, code, project, owner, doctors):
    case_id = identity(code)
    case = db.get(CaseRecord, case_id)
    if case is None:
        case = CaseRecord(id=case_id, patient_id=owner, original_hospital=f"NCI GDC · {code} · {PROJECTS[project]}",
                          review_reason=f"{code} · {project} 公开病理资料", visit_date=None)
        db.add(case)
        db.flush()
    elif case.patient_id != owner:
        raise ValueError(f"Unexpected case owner for {code}")
    for doctor in doctors:
        if db.get(CaseDoctorGrant, (case_id, doctor)) is None:
            db.add(CaseDoctorGrant(case_id=case_id, doctor_id=doctor, granted_at=datetime.now(UTC)))
            record_case_audit(db, "doctor_access_granted", actor_id=owner, actor_role="patient",
                              case_id=case_id, doctor_id=doctor)
    return case


def import_paired(db, root, row, owner, doctors):
    code = row["case_code"]
    report = safe_bytes(root, row["report_path"])
    preview = safe_bytes(root, row["preview_path"])
    registration = safe_bytes(root, row["registration_path"])
    if (hashlib.sha256(report).hexdigest() != row["report_sha256"]
            or hashlib.sha256(preview).hexdigest() != row["slide_preview_sha256"]):
        raise ValueError(f"Dataset checksum mismatch for {code}")
    case = ensure_case(db, code, row["project"], owner, doctors)
    sample_id = identity(f"{code}/sample/{row['sample_id']}")
    sample = db.get(CaseSample, sample_id)
    if sample is None:
        sample = CaseSample(id=sample_id, case_id=case.id, source_hospital="NCI GDC", sample_number=row["sample_code"])
        db.add(sample)
        db.flush()
    # The GDC registration applies to the entire PDF. These coordinates locate its pages.
    with pymupdf.open(stream=report, filetype="pdf") as pdf:
        if pdf.page_count != row["report_pages"]:
            raise ValueError(f"Page count mismatch for {code}")
        pages = [{"kind": "pdf_page", "page": page} for page in range(1, pdf.page_count + 1)]
    assets = [
        dict(add_document(db, case, f"{code}.pdf", "pathology_report", "application/pdf", report,
                          row["report_file_id"], sample, pages),
             source_url=f"https://portal.gdc.cancer.gov/files/{row['report_file_id']}", source_kind="original_report"),
        dict(add_document(db, case, f"{row['slide_code']}-preview.png", "slide_image", "image/png", preview,
                          row["slide_file_id"], sample, [{"kind": "whole_file"}]),
             source_url=row["slide_url"], source_kind="slide_tile"),
    ]
    scope = PublicScope(case_id=case.id, case_code=code, sample_code=sample.sample_number, assets=assets)
    return scope, registration


def import_original(db, root, row, owner, doctors):
    name = row["file_name"]
    code = name[:12]
    data = safe_bytes(root, row["path"])
    if hashlib.md5(data).hexdigest() != row["md5"] or len(data) != row["bytes"]:
        raise ValueError(f"Dataset checksum mismatch for {code}")
    case = ensure_case(db, code, "TCGA-BRCA", owner, doctors)
    kind, media = ("pathology_report", "application/pdf") if name.lower().endswith(".pdf") else ("slide_image", "image/tiff")
    add_document(db, case, name, kind, media, data, row["file_id"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    args = parser.parse_args()
    root = args.dataset.resolve()
    baseline = PublicScope.model_validate_json((PUBLIC_DATA / "scope.json").read_bytes())
    original_root = root / "ml-phase1-source"
    with SessionLocal.begin() as db:
        baseline_case = db.get(CaseRecord, baseline.case_id, with_for_update=True)
        owner = baseline_case.patient_id
        doctors = list(db.scalars(eligible_doctors().join(CaseDoctorGrant, CaseDoctorGrant.doctor_id == Account.id)
                                  .where(CaseDoctorGrant.case_id == baseline.case_id, CaseDoctorGrant.revoked_at.is_(None))
                                  .with_only_columns(Account.id)))
        entries = [import_paired(db, root, row, owner, doctors) for row in read_json(root / "manifest.json")]
        original = read_json(original_root / "manifest.json")
        for row in original:
            import_original(db, original_root, row, owner, doctors)
    cohort = PUBLIC_DATA / "cohort"
    for scope, registration in entries:
        folder = cohort / str(scope.case_id)
        folder.mkdir(parents=True, exist_ok=True)
        for name, data in (("gdc-registration.json", registration), ("scope.json", scope.model_dump_json(indent=2).encode())):
            path = folder / name
            temp = path.with_suffix(".import")
            temp.write_bytes(data)
            temp.replace(path)
    print(f"Imported {len(entries)} paired cases and {len(original)} original files. Doctors granted: {len(doctors)}")


if __name__ == "__main__":
    main()
