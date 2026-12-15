from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.authentication import AccountInfo, Administrator, AuthenticatedAccount, DatabaseSession
from app.case_issues import IssueInfo
from app.case_reviews import ReviewStatus, review_status_expression
from app.cases import Offset, UtcDatetime, accessible_cases, require_patient
from app.models import CaseDocumentVersion, CaseIssue, CaseIssueSubmission, CaseRecord, CaseReview, CaseSample, DoctorApplication, SecurityEvent
from app.security_events import EventType


router = APIRouter(prefix="/api/v1", tags=["角色工作台"])

WorkbenchLimit = Annotated[int, Query(ge=1, le=50)]
ReviewFilter = Annotated[ReviewStatus | None, Query(description="按复核状态筛选病例列表")]
DoctorCaseSearch = Annotated[str, Query(max_length=160, description="按病例编号、来源、样本编号或复核事由查找")]
SupplementOffset = Annotated[int, Query(ge=0, description="补件列表的分页偏移")]
SecurityOffset = Annotated[int, Query(ge=0, description="安全事件列表的分页偏移")]
review_statuses: tuple[ReviewStatus, ...] = ("draft", "submitted", "in_review", "awaiting_supplement", "completed")


class WorkbenchCase(BaseModel):
    case_id: UUID
    original_hospital: str
    visit_date: date | None
    updated_at: UtcDatetime
    review_status: ReviewStatus
    open_issue_count: int
    awaiting_submission_count: int


class WorkbenchSupplement(IssueInfo):
    latest_submitted_at: UtcDatetime | None


class CaseWorkbench(BaseModel):
    case_counts: dict[ReviewStatus, int]
    case_count: int
    supplement_count: int
    cases: list[WorkbenchCase]
    supplements: list[WorkbenchSupplement]


class PatientWorkbench(CaseWorkbench):
    role: Literal["patient"] = "patient"


class DoctorWorkbench(CaseWorkbench):
    role: Literal["doctor"] = "doctor"


class PendingApplication(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    full_name: str
    hospital: str
    department: str
    created_at: UtcDatetime


class WorkbenchSecurityEvent(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_type: EventType
    occurred_at: UtcDatetime


class AdminWorkbench(BaseModel):
    role: Literal["admin"] = "admin"
    pending_application_count: int
    applications: list[PendingApplication]
    security_window_start: UtcDatetime
    security_window_end: UtcDatetime
    security_event_count: int
    security_event_counts: dict[EventType, int]
    security_events: list[WorkbenchSecurityEvent]


def summarize_cases(
    db: Session, account: AccountInfo, review_status: ReviewStatus | None,
    offset: int, supplement_offset: int, limit: int, *, search: str = "",
) -> CaseWorkbench:
    visible = accessible_cases(account.id, account.role).with_only_columns(
        CaseRecord.id.label("case_id"), CaseRecord.original_hospital, CaseRecord.visit_date, CaseRecord.updated_at,
        CaseRecord.review_reason,
    ).cte("visible_cases")
    open_issues = (
        select(CaseIssue)
        .join(visible, visible.c.case_id == CaseIssue.case_id)
        .where(CaseIssue.closed_at.is_(None))
    )
    issue_counts = (
        open_issues.with_only_columns(
            CaseIssue.case_id,
            func.count().label("open_count"),
            func.count().filter(CaseIssue.submission_count == 0).label("awaiting_count"),
        ).group_by(CaseIssue.case_id).subquery()
    )
    awaiting_count = func.coalesce(issue_counts.c.awaiting_count, 0)
    progress = (
        select(
            *visible.c,
            review_status_expression(awaiting_count > 0).label("review_status"),
            func.coalesce(issue_counts.c.open_count, 0).label("open_issue_count"),
            awaiting_count.label("awaiting_submission_count"),
        )
        .select_from(visible)
        .outerjoin(CaseReview, CaseReview.case_id == visible.c.case_id)
        .outerjoin(issue_counts, issue_counts.c.case_id == visible.c.case_id)
        .subquery()
    )
    totals = db.execute(select(progress.c.review_status, func.count()).group_by(progress.c.review_status))
    case_counts = dict.fromkeys(review_statuses, 0)
    case_counts.update((review_state, count) for review_state, count in totals)
    case_count = sum(case_counts.values()) if review_status is None else case_counts[review_status]

    case_page = select(progress)
    if review_status is not None:
        case_page = case_page.where(progress.c.review_status == review_status)
    terms = search.split()
    if terms:
        for term in terms:
            sample_match = select(CaseSample.id).where(
                CaseSample.case_id == progress.c.case_id, CaseSample.sample_number.icontains(term, autoescape=True),
            ).exists()
            matches = [
                progress.c.original_hospital.icontains(term, autoescape=True),
                progress.c.review_reason.icontains(term, autoescape=True),
                sample_match,
            ]
            try:
                case_id = UUID(term)
            except ValueError:
                pass
            else:
                matches.append(progress.c.case_id == case_id)
            case_page = case_page.where(or_(*matches))
        case_count = db.scalar(select(func.count()).select_from(case_page.subquery()))
    cases = db.execute(
        case_page.order_by(progress.c.updated_at.desc(), progress.c.case_id).offset(offset).limit(limit)
    ).mappings()

    if account.role == "patient":
        pending = open_issues.where(CaseIssue.submission_count == 0)
        pending_order = (CaseIssue.opened_at.asc(), CaseIssue.id)
    else:
        pending = open_issues.where(CaseIssue.submission_count > 0)
        pending_order = (CaseIssue.opened_at.desc(), CaseIssue.id)
    supplement_count = db.scalar(pending.with_only_columns(func.count()))
    latest_submission = (
        select(func.max(CaseDocumentVersion.created_at))
        .join_from(CaseIssueSubmission, CaseDocumentVersion, CaseIssueSubmission.version_id == CaseDocumentVersion.id)
        .where(CaseIssueSubmission.issue_id == CaseIssue.id)
        .scalar_subquery()
        .label("latest_submitted_at")
    )
    if account.role == "doctor":
        pending_order = (latest_submission.desc().nulls_last(), *pending_order)
    supplements = db.execute(
        pending.add_columns(latest_submission).order_by(*pending_order).offset(supplement_offset).limit(limit)
    )

    return CaseWorkbench(
        case_counts=case_counts, case_count=case_count, supplement_count=supplement_count,
        cases=[WorkbenchCase.model_validate(row) for row in cases],
        supplements=[
            WorkbenchSupplement(**IssueInfo.model_validate(issue).model_dump(), latest_submitted_at=submitted_at)
            for issue, submitted_at in supplements
        ],
    )


@router.get("/patient/workbench", response_model=PatientWorkbench, summary="查看患者工作台")
def patient_workbench(
    account: AuthenticatedAccount, db: DatabaseSession, response: Response,
    review_status: ReviewFilter = None, offset: Offset = 0, supplement_offset: SupplementOffset = 0,
    limit: WorkbenchLimit = 10,
) -> PatientWorkbench:
    require_patient(account.role)
    summary = summarize_cases(db, account, review_status, offset, supplement_offset, limit)
    response.headers["Cache-Control"] = "private, no-store"
    return PatientWorkbench(**summary.model_dump())


@router.get("/doctor/workbench", response_model=DoctorWorkbench, summary="查看医生工作台")
def doctor_workbench(
    account: AuthenticatedAccount, db: DatabaseSession, response: Response,
    review_status: ReviewFilter = None, offset: Offset = 0, supplement_offset: SupplementOffset = 0,
    limit: WorkbenchLimit = 10, q: DoctorCaseSearch = "",
) -> DoctorWorkbench:
    if account.role != "doctor":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "需要医生账号")
    summary = summarize_cases(db, account, review_status, offset, supplement_offset, limit, search=q)
    response.headers["Cache-Control"] = "private, no-store"
    return DoctorWorkbench(**summary.model_dump())


@router.get("/admin/workbench", response_model=AdminWorkbench, summary="查看管理员工作台")
def admin_workbench(
    _admin: Administrator, db: DatabaseSession, response: Response,
    offset: Offset = 0, security_offset: SecurityOffset = 0, limit: WorkbenchLimit = 10,
) -> AdminWorkbench:
    window_end = datetime.now(UTC)
    window_start = window_end - timedelta(hours=24)
    pending = select(DoctorApplication).where(DoctorApplication.status == "pending")
    pending_count = db.scalar(pending.with_only_columns(func.count(), maintain_column_froms=True))
    applications = db.scalars(
        pending.order_by(DoctorApplication.created_at, DoctorApplication.id).offset(offset).limit(limit)
    )

    recent = select(SecurityEvent).where(SecurityEvent.occurred_at >= window_start, SecurityEvent.occurred_at < window_end)
    event_totals = db.execute(
        recent.with_only_columns(SecurityEvent.event_type, func.count()).group_by(SecurityEvent.event_type)
    )
    event_counts = {event_type: count for event_type, count in event_totals}
    events = db.scalars(
        recent.order_by(SecurityEvent.occurred_at.desc(), SecurityEvent.id.desc()).offset(security_offset).limit(limit)
    )

    response.headers["Cache-Control"] = "private, no-store"
    return AdminWorkbench(
        pending_application_count=pending_count,
        applications=[PendingApplication.model_validate(application) for application in applications],
        security_window_start=window_start, security_window_end=window_end,
        security_event_count=sum(event_counts.values()), security_event_counts=event_counts,
        security_events=[WorkbenchSecurityEvent.model_validate(event) for event in events],
    )
