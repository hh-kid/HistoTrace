from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.orm import Session

from app.authentication import AccountInfo, AuthenticatedAccount, DatabaseSession, LockedSessionAccount
from app.case_documents import readable_version
from app.case_evidence import EvidenceInput, validate_locator
from app.cases import UtcDatetime, accessible_cases, case_not_found, lock_doctor_case, non_null_text, owned_case, require_patient
from app.models import CaseDocumentVersion, CaseIssue, CaseRecord, CaseReview, CaseReviewEvidence


router = APIRouter(prefix="/api/v1/cases/{case_id}/review", tags=["病例送审与复核"])

ReviewStatus = Literal["draft", "submitted", "in_review", "awaiting_supplement", "completed"]


class ReviewCompletion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000, pattern=non_null_text)]
    evidence: Annotated[list[EvidenceInput], Field(max_length=10)] = Field(default_factory=list)

    @field_validator("evidence")
    @classmethod
    def distinct_evidence(cls, evidence: list[EvidenceInput]) -> list[EvidenceInput]:
        if len({item.model_dump_json() for item in evidence}) != len(evidence):
            raise ValueError("复核意见包含重复的资料引用")
        return evidence


class ReviewInfo(BaseModel):
    case_id: UUID
    status: ReviewStatus
    open_issue_count: int
    awaiting_submission_count: int
    submitted_by: UUID | None = None
    submitted_at: UtcDatetime | None = None
    started_by: UUID | None = None
    started_at: UtcDatetime | None = None
    completed_by: UUID | None = None
    completed_at: UtcDatetime | None = None
    note: str | None = None
    evidence: list[EvidenceInput] = Field(default_factory=list)


def review_status_expression(awaiting_supplement: ColumnElement[bool]) -> ColumnElement[str]:
    return case(
        (CaseReview.case_id.is_(None), "draft"),
        (CaseReview.completed_at.is_not(None), "completed"),
        (awaiting_supplement, "awaiting_supplement"),
        (CaseReview.started_at.is_(None), "submitted"),
        else_="in_review",
    )


def get_review_info(db: Session, case_id: UUID, account_id: UUID, role: str) -> ReviewInfo:
    allowed = accessible_cases(account_id, role).where(CaseRecord.id == case_id)
    open_issues = (
        select(func.count()).select_from(CaseIssue)
        .where(CaseIssue.case_id == case_id, CaseIssue.closed_at.is_(None))
    )
    awaiting_submission = open_issues.where(CaseIssue.submission_count == 0)
    result = db.execute(
        allowed.with_only_columns(
            CaseRecord.id, CaseReview, open_issues.scalar_subquery(), awaiting_submission.scalar_subquery(),
            review_status_expression(awaiting_submission.scalar_subquery() > 0),
        ).outerjoin(CaseReview, CaseReview.case_id == CaseRecord.id)
    ).one_or_none()
    if result is None:
        raise case_not_found()

    _, review, open_count, awaiting_count, review_status = result
    if review is None:
        return ReviewInfo(
            case_id=case_id, status=review_status, open_issue_count=open_count, awaiting_submission_count=awaiting_count,
        )

    evidence: list[EvidenceInput] = []
    if review.completed_at is not None:
        rows = db.execute(
            select(CaseDocumentVersion.document_id, CaseDocumentVersion.version, CaseReviewEvidence.locator)
            .join_from(CaseReviewEvidence, CaseDocumentVersion, CaseDocumentVersion.id == CaseReviewEvidence.version_id)
            .where(CaseReviewEvidence.case_id == case_id).order_by(CaseReviewEvidence.position)
        )
        evidence = [EvidenceInput.model_validate(row._mapping) for row in rows]
    return ReviewInfo(
        case_id=case_id, status=review_status, open_issue_count=open_count, awaiting_submission_count=awaiting_count,
        submitted_by=review.submitted_by, submitted_at=review.submitted_at,
        started_by=review.started_by, started_at=review.started_at,
        completed_by=review.completed_by, completed_at=review.completed_at, note=review.note, evidence=evidence,
    )


@router.get("", response_model=ReviewInfo, summary="查看病例送审进度与复核意见")
def get_review(case_id: UUID, response: Response, account: AuthenticatedAccount, db: DatabaseSession) -> ReviewInfo:
    response.headers["Cache-Control"] = "private, no-store"
    return get_review_info(db, case_id, account.id, account.role)


def save_review(db: Session, response: Response, case_id: UUID, account_id: UUID, role: str) -> ReviewInfo:
    info = get_review_info(db, case_id, account_id, role)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return info


@router.post("/submit", response_model=ReviewInfo, summary="患者提交病例复核")
def submit_review(
    case_id: UUID, response: Response, account: LockedSessionAccount, db: DatabaseSession,
) -> ReviewInfo:
    require_patient(account.role)
    owned_case(db, case_id, account.id, lock=True)
    if db.get(CaseReview, case_id) is None:
        db.add(CaseReview(case_id=case_id, submitted_by=account.id))
    return save_review(db, response, case_id, account.id, account.role)


@router.post("/start", response_model=ReviewInfo, summary="医生开始复核")
def start_review(case_id: UUID, response: Response, account: LockedSessionAccount, db: DatabaseSession) -> ReviewInfo:
    lock_doctor_case(db, case_id, account.id, account.role)
    review = db.get(CaseReview, case_id)
    if review is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "患者尚未提交复核")
    if review.started_at is None:
        review.started_by = account.id
        review.started_at = datetime.now(UTC)
    return save_review(db, response, case_id, account.id, account.role)


@router.post("/complete", response_model=ReviewInfo, summary="医生保存复核意见并确认完成")
def complete_review(
    case_id: UUID, payload: ReviewCompletion, response: Response, account: LockedSessionAccount, db: DatabaseSession,
) -> ReviewInfo:
    lock_doctor_case(db, case_id, account.id, account.role)
    review = db.get(CaseReview, case_id)
    if review is None or review.started_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "请先开始复核")
    if review.completed_at is not None:
        info = get_review_info(db, case_id, account.id, account.role)
        if info.completed_by != account.id or info.note != payload.note or info.evidence != payload.evidence:
            raise HTTPException(status.HTTP_409_CONFLICT, "病例已完成复核")
        response.headers["Cache-Control"] = "private, no-store"
        return info
    open_issue = db.scalar(
        select(CaseIssue.id).where(CaseIssue.case_id == case_id, CaseIssue.closed_at.is_(None)).limit(1)
    )
    if open_issue is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "请先确认并关闭所有补件待办")

    identity = AccountInfo.model_validate(account, from_attributes=True)
    for position, item in enumerate(payload.evidence):
        record, path = readable_version(db, case_id, item.document_id, item.version, identity)
        validate_locator(item.locator, record.media_type, path)
        db.add(CaseReviewEvidence(
            case_id=case_id, position=position, version_id=record.id, locator=item.locator.model_dump(exclude_none=True),
        ))
    review.completed_by = account.id
    review.completed_at = datetime.now(UTC)
    review.note = payload.note
    return save_review(db, response, case_id, account.id, account.role)
