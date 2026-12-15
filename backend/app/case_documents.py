from datetime import date
from pathlib import Path as FilePath
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Path, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from sqlalchemy import Select, and_, select
from sqlalchemy.orm import Session

from app.authentication import AccountInfo, AuthenticatedAccount, DatabaseSession, LockedSessionAccount
from app.case_audit import CaseAuditType, record_case_audit
from app.case_issues import submission_issue
from app.cases import Limit, Offset, UtcDatetime, accessible_cases, case_not_found, non_null_text, owned_case, require_patient
from app.document_content import (
    PdfPage, TableWindow, csv_media_type, pdf_media_type, read_csv_rows, read_pdf_page, read_xlsx_rows, xlsx_media_type,
)
from app.document_storage import document_path, max_file_bytes, store_upload
from app.models import (
    CaseDocument, CaseDocumentVersion, CaseIssue, CaseIssueSubmission, CaseRecord, DocumentExtraction,
)

router = APIRouter(prefix="/api/v1/cases/{case_id}/documents", tags=["病例资料"])

DocumentType = Literal["pathology_report", "imaging_report", "lab_result", "discharge_summary", "slide_image", "other"]
VersionNumber = Annotated[int, Path(ge=1, le=2_147_483_647)]
upload_body_limit = max_file_bytes + 64 * 1024
inline_types = {"application/pdf", "image/jpeg", "image/png"}


class VersionInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    version: int
    filename: str
    media_type: str
    size_bytes: int
    sha256: str
    created_at: UtcDatetime


class DocumentInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    case_id: UUID
    document_type: DocumentType
    source_hospital: str
    examination_date: date | None
    sample_number: str | None
    latest_version: int
    created_at: UtcDatetime
    source_provenance: str = "user_uploaded_unclassified"
    extraction_provenance: str = "not_extracted"
    analysis_status: str = "not_analyzed"

    @classmethod
    def from_version(cls, document: CaseDocument, extraction: DocumentExtraction | None) -> "DocumentInfo":
        data = cls.model_validate(document).model_dump()
        if extraction is not None:
            analysis = extraction.result
            data.update(
                source_provenance=analysis.get("source_provenance", data["source_provenance"]),
                extraction_provenance=analysis.get("extraction_provenance", "system_extraction"),
                analysis_status=analysis.get("status", data["analysis_status"]),
            )
        return cls.model_validate(data)


class PdfPageInfo(PdfPage):
    document_id: UUID
    version: int


class TableWindowInfo(TableWindow):
    document_id: UUID
    version: int


def document_not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "资料或版本不存在", headers={"Cache-Control": "no-store"})


def accessible_documents(case_id: UUID, account: AccountInfo) -> Select[tuple[CaseDocument]]:
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
    return select(CaseDocument).where(CaseDocument.case_id == case_id, allowed.exists())


def save_version(
    db: Session, document: CaseDocument, upload: UploadFile, patient_id: UUID, issue: CaseIssue | None,
) -> VersionInfo:
    stored = store_upload(upload)
    try:
        document.latest_version += 1
        version = CaseDocumentVersion(
            id=stored.id, document_id=document.id, version=document.latest_version,
            filename=stored.filename, media_type=stored.media_type,
            size_bytes=stored.size_bytes, sha256=stored.sha256,
        )
        db.add(version)
        db.flush()
        if issue is not None:
            db.add(CaseIssueSubmission(version_id=version.id, issue_id=issue.id, submitted_by=patient_id))
            issue.submission_count += 1
            db.flush()
        result = VersionInfo.model_validate(version)
    except BaseException:
        document_path(stored.id).unlink(missing_ok=True)
        raise
    # Keep the file if the commit outcome is unknown, so a committed row can still be read.
    db.commit()
    return result


@router.post(
    "", response_model=DocumentInfo, status_code=status.HTTP_201_CREATED, summary="上传病例资料",
    max_body_size=upload_body_limit,
    form_limits={"max_files": 1, "max_fields": 5, "max_part_size": 4096},
)
def create_document(
    case_id: UUID, account: LockedSessionAccount, db: DatabaseSession,
    file: Annotated[UploadFile, File()],
    document_type: Annotated[DocumentType, Form()],
    source_hospital: Annotated[str, Form(min_length=1, max_length=160, pattern=non_null_text)],
    examination_date: Annotated[date | None, Form()] = None,
    sample_number: Annotated[str | None, Form(max_length=80, pattern=non_null_text)] = None,
    issue_id: Annotated[UUID | None, Form()] = None,
) -> DocumentInfo:
    require_patient(account.role)
    owned_case(db, case_id, account.id, lock=True)
    issue = submission_issue(db, case_id, issue_id)
    source_hospital = source_hospital.strip()
    if not source_hospital:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "请填写资料的来源医院")
    sample_number = sample_number.strip() if sample_number else ""
    document = CaseDocument(
        case_id=case_id, document_type=document_type, source_hospital=source_hospital,
        examination_date=examination_date, sample_number=sample_number or None,
        latest_version=0,
    )
    db.add(document)
    db.flush()
    save_version(db, document, file, account.id, issue)
    return DocumentInfo.model_validate(document)


@router.get("", response_model=list[DocumentInfo], summary="查看病例资料清单")
def list_documents(
    case_id: UUID, account: AuthenticatedAccount, db: DatabaseSession, offset: Offset = 0, limit: Limit = 20,
) -> list[DocumentInfo]:
    if db.scalar(accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)) is None:
        raise case_not_found()
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == CaseDocument.case_id).exists()
    rows = db.execute(
        select(CaseDocument, DocumentExtraction)
        .join(CaseDocumentVersion, and_(
            CaseDocumentVersion.document_id == CaseDocument.id,
            CaseDocumentVersion.version == CaseDocument.latest_version,
        ))
        .outerjoin(DocumentExtraction, DocumentExtraction.version_id == CaseDocumentVersion.id)
        .where(CaseDocument.case_id == case_id, allowed)
        .order_by(CaseDocument.created_at.desc(), CaseDocument.id.desc())
        .offset(offset).limit(limit)
    )
    return [DocumentInfo.from_version(document, extraction) for document, extraction in rows]


@router.post(
    "/{document_id}/versions", response_model=VersionInfo, status_code=status.HTTP_201_CREATED,
    summary="上传同一份资料的新版本", max_body_size=upload_body_limit,
    form_limits={"max_files": 1, "max_fields": 1},
)
def add_version(
    case_id: UUID, document_id: UUID, account: LockedSessionAccount, db: DatabaseSession,
    file: Annotated[UploadFile, File()],
    issue_id: Annotated[UUID | None, Form()] = None,
) -> VersionInfo:
    require_patient(account.role)
    owned_case(db, case_id, account.id, lock=True)
    document = db.scalar(
        select(CaseDocument)
        .where(CaseDocument.case_id == case_id, CaseDocument.id == document_id)
        .with_for_update()
    )
    if document is None:
        raise document_not_found()
    issue = submission_issue(db, case_id, issue_id)
    return save_version(db, document, file, account.id, issue)


@router.get("/{document_id}/versions", response_model=list[VersionInfo], summary="查看资料的版本记录")
def list_versions(
    case_id: UUID, document_id: UUID, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> list[VersionInfo]:
    document = accessible_documents(case_id, account).where(CaseDocument.id == document_id)
    if db.scalar(document) is None:
        raise document_not_found()
    versions = db.scalars(
        select(CaseDocumentVersion)
        .where(CaseDocumentVersion.document_id == document_id, document.exists())
        .order_by(CaseDocumentVersion.version.desc()).offset(offset).limit(limit)
    )
    return [VersionInfo.model_validate(version) for version in versions]


def readable_version(
    db: Session, case_id: UUID, document_id: UUID, version: int, account: AccountInfo,
) -> tuple[CaseDocumentVersion, FilePath]:
    document = accessible_documents(case_id, account).where(CaseDocument.id == document_id)
    record = db.scalar(
        select(CaseDocumentVersion).where(
            CaseDocumentVersion.document_id == document_id, CaseDocumentVersion.version == version, document.exists(),
        )
    )
    if record is None:
        raise document_not_found()
    path = document_path(record.id)
    if not path.is_file():
        raise document_not_found()
    return record, path


def audit_document_access(
    db: Session, event_type: CaseAuditType, account: AccountInfo, case_id: UUID, document_id: UUID, version: int,
) -> None:
    record_case_audit(
        db, event_type, actor_id=account.id, actor_role=account.role,
        case_id=case_id, document_id=document_id, version=version,
    )
    db.commit()


@router.get(
    "/{document_id}/versions/{version}/file", response_class=FileResponse, summary="预览或下载资料原件",
)
def get_file(
    case_id: UUID, document_id: UUID, version: VersionNumber, account: AuthenticatedAccount,
    db: DatabaseSession, download: bool = False,
) -> FileResponse:
    record, path = readable_version(db, case_id, document_id, version, account)
    disposition = "inline" if not download and record.media_type in inline_types else "attachment"
    response = FileResponse(
        path, media_type=record.media_type, filename=record.filename, content_disposition_type=disposition,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
    )
    event_type = "document_preview_requested" if disposition == "inline" else "document_download_requested"
    audit_document_access(db, event_type, account, case_id, document_id, version)
    return response


@router.get(
    "/{document_id}/versions/{version}/text", response_model=PdfPageInfo, summary="读取 PDF 指定页的文字",
)
def get_page_text(
    case_id: UUID, document_id: UUID, version: VersionNumber, account: AuthenticatedAccount,
    db: DatabaseSession, page: Annotated[int, Query(ge=1)] = 1,
) -> PdfPageInfo:
    record, path = readable_version(db, case_id, document_id, version, account)
    if record.media_type != pdf_media_type:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "该接口支持 PDF")
    result = read_pdf_page(path, page)
    response = PdfPageInfo(document_id=document_id, version=version, **result.model_dump())
    audit_document_access(db, "document_text_read", account, case_id, document_id, version)
    return response


@router.get(
    "/{document_id}/versions/{version}/rows", response_model=TableWindowInfo, summary="读取 CSV 或 XLSX 的表格行",
)
def get_table_rows(
    case_id: UUID, document_id: UUID, version: VersionNumber, account: AuthenticatedAccount,
    db: DatabaseSession, sheet: Annotated[str | None, Query(min_length=1, max_length=255)] = None,
    start_row: Annotated[int, Query(ge=1, le=100_000)] = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> TableWindowInfo:
    record, path = readable_version(db, case_id, document_id, version, account)
    if record.media_type == csv_media_type:
        if sheet is not None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "CSV 文件没有工作表")
        result = read_csv_rows(path, start_row, limit)
    elif record.media_type == xlsx_media_type:
        result = read_xlsx_rows(path, sheet, start_row, limit)
    else:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "该接口支持 CSV 和 XLSX")
    response = TableWindowInfo(document_id=document_id, version=version, **result.model_dump())
    audit_document_access(db, "document_rows_read", account, case_id, document_id, version)
    return response
