from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.authentication import AuthenticatedAccount, DatabaseSession, LockedSessionAccount
from app.cases import Limit, Offset, UtcDatetime, accessible_cases, case_not_found, lock_doctor_case, non_null_text
from app.models import CaseDocumentVersion, CaseIssue, CaseIssueSubmission, CaseRecord, CaseReview


router = APIRouter(prefix="/api/v1/cases/{case_id}/issues", tags=["病例补件待办"])

IssueText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=non_null_text)
]


class IssueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: IssueText


class IssueCloseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submission_count: Annotated[int, Field(strict=True, ge=0)]
    note: IssueText | None = None


class IssueInfo(IssueInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    case_id: UUID
    status: Literal["awaiting_submission", "awaiting_confirmation", "closed"]
    opened_by: UUID
    opened_at: UtcDatetime
    submission_count: int
    closed_by: UUID | None
    closed_at: UtcDatetime | None
    close_note: str | None
    graph_context: dict | None = None


class SubmissionInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    document_id: UUID
    version: int
    version_id: UUID
    filename: str
    submitted_by: UUID
    submitted_at: UtcDatetime


def issues_for_case(case_id: UUID) -> Select[tuple[CaseIssue]]:
    return select(CaseIssue).where(CaseIssue.case_id == case_id)


def require_issue(issue: CaseIssue | None) -> CaseIssue:
    if issue is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "补件待办不存在", headers={"Cache-Control": "no-store"})
    return issue


def submission_issue(db: Session, case_id: UUID, issue_id: UUID | None) -> CaseIssue | None:
    # The upload routes hold the case lock shared with closure.
    if issue_id is None:
        return None
    issue = require_issue(db.scalar(issues_for_case(case_id).where(CaseIssue.id == issue_id)))
    if issue.closed_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "补件待办已关闭")
    return issue


@router.post("", response_model=IssueInfo, status_code=status.HTTP_201_CREATED, summary="医生发起补件待办")
def create_issue(
    case_id: UUID, payload: IssueInput, response: Response, account: LockedSessionAccount, db: DatabaseSession,
) -> IssueInfo:
    lock_doctor_case(db, case_id, account.id, account.role)
    return save_issue(db, case_id, account.id, payload.description, response)


def save_issue(db: Session, case_id: UUID, doctor_id: UUID, description: str, response: Response,
               *, graph_context: dict | None = None) -> IssueInfo:
    """Create a supplement request while the caller holds the authorized case lock."""
    review = db.get(CaseReview, case_id)
    if review is not None and review.completed_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "病例已完成复核")
    issue = CaseIssue(case_id=case_id, description=description, opened_by=doctor_id, submission_count=0,
                      graph_context=graph_context)
    db.add(issue)
    db.flush()
    result = IssueInfo.model_validate(issue)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result


@router.get("", response_model=list[IssueInfo], summary="查看病例补件待办")
def list_issues(
    case_id: UUID, response: Response, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> list[IssueInfo]:
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
    if db.scalar(allowed) is None:
        raise case_not_found()
    issues = db.scalars(
        issues_for_case(case_id).where(allowed.exists())
        .order_by(CaseIssue.opened_at.desc(), CaseIssue.id.desc()).offset(offset).limit(limit)
    )
    response.headers["Cache-Control"] = "private, no-store"
    return [IssueInfo.model_validate(issue) for issue in issues]


@router.get("/{issue_id}", response_model=IssueInfo, summary="查看补件待办详情")
def get_issue(
    case_id: UUID, issue_id: UUID, response: Response, account: AuthenticatedAccount, db: DatabaseSession,
) -> IssueInfo:
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
    issue = require_issue(db.scalar(issues_for_case(case_id).where(CaseIssue.id == issue_id, allowed.exists())))
    response.headers["Cache-Control"] = "private, no-store"
    return IssueInfo.model_validate(issue)


@router.get("/{issue_id}/submissions", response_model=list[SubmissionInfo], summary="查看补交的资料版本")
def list_submissions(
    case_id: UUID, issue_id: UUID, response: Response, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> list[SubmissionInfo]:
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
    issue = issues_for_case(case_id).where(CaseIssue.id == issue_id, allowed.exists())
    require_issue(db.scalar(issue))
    submissions = db.execute(
        select(
            CaseDocumentVersion.document_id, CaseDocumentVersion.version, CaseIssueSubmission.version_id,
            CaseDocumentVersion.filename, CaseIssueSubmission.submitted_by,
            CaseDocumentVersion.created_at.label("submitted_at"),
        )
        .join_from(CaseIssueSubmission, CaseDocumentVersion, CaseDocumentVersion.id == CaseIssueSubmission.version_id)
        .where(CaseIssueSubmission.issue_id == issue_id, issue.exists())
        .order_by(CaseDocumentVersion.created_at.desc(), CaseIssueSubmission.version_id.desc())
        .offset(offset).limit(limit)
    )
    response.headers["Cache-Control"] = "private, no-store"
    return [SubmissionInfo.model_validate(submission) for submission in submissions]


@router.post("/{issue_id}/close", response_model=IssueInfo, summary="医生确认补件并关闭待办")
def close_issue(
    case_id: UUID, issue_id: UUID, payload: IssueCloseInput, response: Response, account: LockedSessionAccount,
    db: DatabaseSession,
) -> IssueInfo:
    lock_doctor_case(db, case_id, account.id, account.role)
    issue = require_issue(db.scalar(issues_for_case(case_id).where(CaseIssue.id == issue_id)))
    if issue.graph_context and issue.closed_at is None:
        raise HTTPException(409, "请从跨院重核验结果确认交接证据")
    return close_loaded_issue(db, issue, account.id, payload, response)


def close_loaded_issue(db: Session, issue: CaseIssue, doctor_id: UUID, payload: IssueCloseInput,
                       response: Response) -> IssueInfo:
    if issue.submission_count == 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "收到补件后才能确认关闭")
    if payload.submission_count != issue.submission_count:
        raise HTTPException(status.HTTP_409_CONFLICT, "补交资料已更新，请重新查看后确认")
    if issue.closed_at is None:
        issue.closed_by = doctor_id
        issue.closed_at = datetime.now(UTC)
        issue.close_note = payload.note
    result = IssueInfo.model_validate(issue)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result
