from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Response, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.authentication import AccountInfo, AuthenticatedAccount, DatabaseSession, LockedSessionAccount
from app.case_documents import DocumentInfo, VersionInfo
from app.case_issues import IssueInfo, issues_for_case
from app.case_reviews import ReviewInfo, get_review_info
from app.case_samples import SampleInfo
from app.cases import CaseInfo, Limit, Offset, UtcDatetime, accessible_cases, case_not_found, lock_doctor_case, owned_case
from app.handoff_pdf import HandoffFontUnavailable, render_handoff_pdf
from app.models import (
    CaseDocument, CaseDocumentVersion, CaseHandoff, CaseIssue, CaseRecord, CaseSample, DocumentExtraction,
)


router = APIRouter(prefix="/api/v1/cases/{case_id}/handoffs", tags=["病例交接清单"])

HandoffVersion = Annotated[int, Path(ge=1, le=2_147_483_647)]


class HandoffDocument(DocumentInfo):
    file_version: VersionInfo


class HandoffSnapshot(BaseModel):
    case: CaseInfo
    samples: list[SampleInfo]
    documents: list[HandoffDocument]
    issues: list[IssueInfo]
    review: ReviewInfo
    validation_scope: str = "source_documents"


class HandoffSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    case_id: UUID
    version: int
    created_by: UUID
    created_at: UtcDatetime


class HandoffInfo(HandoffSummary):
    snapshot: HandoffSnapshot


@router.post(
    "", response_model=HandoffInfo, status_code=status.HTTP_201_CREATED, summary="生成病例交接清单",
    responses={status.HTTP_200_OK: {"model": HandoffInfo, "description": "复用内容相同的最新清单"}},
)
def create_handoff(
    case_id: UUID, response: Response, account: LockedSessionAccount, db: DatabaseSession,
) -> HandoffInfo:
    # Source writes and permission changes use this same case lock.
    if account.role == "patient":
        case = owned_case(db, case_id, account.id, lock=True)
    else:
        case = lock_doctor_case(db, case_id, account.id, account.role)

    samples = db.scalars(
        select(CaseSample).where(CaseSample.case_id == case_id)
        .order_by(CaseSample.source_hospital, CaseSample.sample_number, CaseSample.id)
    )
    documents = list(db.execute(
        select(CaseDocument, CaseDocumentVersion, DocumentExtraction).join(
            CaseDocumentVersion, and_(
                CaseDocumentVersion.document_id == CaseDocument.id,
                CaseDocumentVersion.version == CaseDocument.latest_version,
            ),
        )
        .outerjoin(DocumentExtraction, DocumentExtraction.version_id == CaseDocumentVersion.id)
        .where(CaseDocument.case_id == case_id)
        .order_by(CaseDocument.created_at.desc(), CaseDocument.id)
    ))
    issues = db.scalars(
        issues_for_case(case_id).order_by(CaseIssue.opened_at.desc(), CaseIssue.id)
    )
    snapshot = HandoffSnapshot(
        case=CaseInfo.model_validate(case),
        samples=[SampleInfo.model_validate(sample) for sample in samples],
        documents=[
            HandoffDocument(
                **DocumentInfo.from_version(document, extraction).model_dump(),
                file_version=VersionInfo.model_validate(file_version),
            )
            for document, file_version, extraction in documents
        ],
        issues=[IssueInfo.model_validate(issue) for issue in issues],
        review=get_review_info(db, case_id, account.id, account.role),
        validation_scope=(
            "internal_test" if any(
                (extraction.result if extraction else {}).get("source_provenance") == "internal_generated"
                for _, _, extraction in documents
            ) else "source_documents"
        ),
    ).model_dump(mode="json")

    latest = db.scalar(
        select(CaseHandoff).where(CaseHandoff.case_id == case_id)
        .order_by(CaseHandoff.version.desc()).limit(1)
    )
    if latest is not None and latest.snapshot == snapshot:
        handoff = latest
        response.status_code = status.HTTP_200_OK
    else:
        handoff = CaseHandoff(
            case_id=case_id, version=1 if latest is None else latest.version + 1,
            created_by=account.id, snapshot=snapshot,
        )
        db.add(handoff)
        db.flush()

    info = HandoffInfo.model_validate(handoff)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return info


@router.get("", response_model=list[HandoffSummary], summary="查看病例交接清单版本")
def list_handoffs(
    case_id: UUID, response: Response, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> list[HandoffSummary]:
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
    if db.scalar(allowed.with_only_columns(CaseRecord.id)) is None:
        raise case_not_found()
    handoffs = db.scalars(
        select(CaseHandoff).where(CaseHandoff.case_id == case_id, allowed.exists())
        .order_by(CaseHandoff.version.desc()).offset(offset).limit(limit)
    )
    response.headers["Cache-Control"] = "private, no-store"
    return [HandoffSummary.model_validate(handoff) for handoff in handoffs]


def readable_handoff(case_id: UUID, version: int, account: AccountInfo, db: Session) -> HandoffInfo:
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
    handoff = db.scalar(
        select(CaseHandoff).where(CaseHandoff.case_id == case_id, CaseHandoff.version == version, allowed.exists())
    )
    if handoff is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "交接清单不存在", headers={"Cache-Control": "no-store"})
    return HandoffInfo.model_validate(handoff)


@router.get("/{version}", response_model=HandoffInfo, summary="查看指定版本的病例交接清单")
def get_handoff(
    case_id: UUID, version: HandoffVersion, response: Response, account: AuthenticatedAccount, db: DatabaseSession,
) -> HandoffInfo:
    info = readable_handoff(case_id, version, account, db)
    response.headers["Cache-Control"] = "private, no-store"
    return info


@router.get(
    "/{version}/pdf", response_class=Response, summary="下载指定版本的病例交接清单 PDF",
    responses={200: {"content": {"application/pdf": {"schema": {"type": "string", "format": "binary"}}}}},
)
def export_handoff(
    case_id: UUID, version: HandoffVersion, account: AuthenticatedAccount, db: DatabaseSession,
) -> Response:
    info = readable_handoff(case_id, version, account, db)
    db.rollback()  # Release the connection before rendering the saved snapshot.
    try:
        content = render_handoff_pdf(info)
    except HandoffFontUnavailable as error:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "服务端未配置可用的中文 PDF 字体",
            headers={"Cache-Control": "no-store"},
        ) from error
    return Response(
        content, media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="case-{case_id}-handoff-v{version}.pdf"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
