from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel
from sqlalchemy import Integer, String, Uuid, case, cast, func, literal, null, select, true, union_all

from app.authentication import AuthenticatedAccount, DatabaseSession
from app.cases import Limit, Offset, UtcDatetime, accessible_cases, case_not_found
from app.models import CaseDocument, CaseDocumentVersion, CaseIssue, CaseIssueSubmission, CaseRecord, CaseReview


router = APIRouter(prefix="/api/v1/cases/{case_id}/timeline", tags=["病例时间线"])

EventType = Literal[
    "case_created", "review_submitted", "review_started", "review_completed",
    "document_uploaded", "issue_opened", "supplement_submitted", "issue_closed",
]


class TimelineEvent(BaseModel):
    event_type: EventType
    event_id: UUID
    occurred_at: UtcDatetime
    actor_id: UUID
    issue_id: UUID | None
    document_id: UUID | None
    version: int | None
    filename: str | None


def case_events(case_id: UUID):
    no_id = cast(null(), Uuid)
    no_version = cast(null(), Integer)
    no_filename = cast(null(), String)

    created = select(
        literal("case_created").label("event_type"),
        CaseRecord.id.label("event_id"),
        CaseRecord.created_at.label("occurred_at"),
        CaseRecord.patient_id.label("actor_id"),
        no_id.label("issue_id"),
        no_id.label("document_id"),
        no_version.label("version"),
        no_filename.label("filename"),
    ).where(CaseRecord.id == case_id)

    uploads = (
        select(
            case(
                (CaseIssueSubmission.issue_id.is_not(None), "supplement_submitted"),
                else_="document_uploaded",
            ),
            CaseDocumentVersion.id,
            CaseDocumentVersion.created_at,
            func.coalesce(CaseIssueSubmission.submitted_by, CaseRecord.patient_id),
            CaseIssueSubmission.issue_id,
            CaseDocument.id,
            CaseDocumentVersion.version,
            CaseDocumentVersion.filename,
        )
        .select_from(CaseDocument)
        .join(CaseRecord, CaseRecord.id == CaseDocument.case_id)
        .join(CaseDocumentVersion, CaseDocumentVersion.document_id == CaseDocument.id)
        .outerjoin(CaseIssueSubmission, CaseIssueSubmission.version_id == CaseDocumentVersion.id)
        .where(CaseDocument.case_id == case_id)
    )

    opened = select(
        literal("issue_opened"), CaseIssue.id, CaseIssue.opened_at, CaseIssue.opened_by,
        CaseIssue.id, no_id, no_version, no_filename,
    ).where(CaseIssue.case_id == case_id)
    closed = select(
        literal("issue_closed"), CaseIssue.id, CaseIssue.closed_at, CaseIssue.closed_by,
        CaseIssue.id, no_id, no_version, no_filename,
    ).where(CaseIssue.case_id == case_id, CaseIssue.closed_at.is_not(None))

    submitted = select(
        literal("review_submitted"), CaseReview.case_id, CaseReview.submitted_at, CaseReview.submitted_by,
        no_id, no_id, no_version, no_filename,
    ).where(CaseReview.case_id == case_id)
    started = select(
        literal("review_started"), CaseReview.case_id, CaseReview.started_at, CaseReview.started_by,
        no_id, no_id, no_version, no_filename,
    ).where(CaseReview.case_id == case_id, CaseReview.started_at.is_not(None))
    completed = select(
        literal("review_completed"), CaseReview.case_id, CaseReview.completed_at, CaseReview.completed_by,
        no_id, no_id, no_version, no_filename,
    ).where(CaseReview.case_id == case_id, CaseReview.completed_at.is_not(None))

    return union_all(created, uploads, opened, closed, submitted, started, completed).subquery()


@router.get("", response_model=list[TimelineEvent], summary="查看病例处理时间线")
def list_case_timeline(
    case_id: UUID, response: Response, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> list[TimelineEvent]:
    allowed = (
        accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
        .with_only_columns(CaseRecord.id).subquery()
    )
    events = case_events(case_id)
    page = (
        select(events).order_by(events.c.occurred_at.desc(), events.c.event_type, events.c.event_id)
        .offset(offset).limit(limit).subquery()
    )
    # An outer join preserves the distinction between an empty page and a case outside the account's access.
    rows = db.execute(
        select(page).select_from(allowed.outerjoin(page, true()))
        .order_by(page.c.occurred_at.desc(), page.c.event_type, page.c.event_id)
    ).mappings().all()
    if not rows:
        raise case_not_found()

    response.headers["Cache-Control"] = "private, no-store"
    return [TimelineEvent.model_validate(row) for row in rows if row["event_id"] is not None]
