from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator
from sqlalchemy import select

from app.authentication import Administrator, AuthenticatedAccount, DatabaseSession, change_account_role
from app.models import Account, DoctorApplication

router = APIRouter(prefix="/api/v1", tags=["医生资格审核"])

ApplicationStatus = Literal["pending", "approved", "rejected"]
non_null_text = r"^[^\x00]+$"
ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=non_null_text)
]
Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=100)]


class ApplicationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: ShortText
    hospital: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=non_null_text)
    ]
    department: ShortText
    license_number: ShortText


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
    note: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=non_null_text)
    ] | None = None

    @model_validator(mode="after")
    def require_rejection_reason(self) -> "ReviewRequest":
        if self.decision == "rejected" and self.note is None:
            raise ValueError("驳回申请时请填写原因")
        return self


class ApplicationInfo(ApplicationRequest):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    account_id: UUID
    status: ApplicationStatus
    created_at: datetime
    reviewed_at: datetime | None
    reviewed_by: UUID | None
    review_note: str | None


@router.post(
    "/doctor-applications", response_model=ApplicationInfo,
    status_code=status.HTTP_201_CREATED, summary="提交医生资格申请",
)
def submit_application(
    payload: ApplicationRequest, applicant: AuthenticatedAccount, db: DatabaseSession,
) -> ApplicationInfo:
    account = db.scalar(select(Account).where(Account.id == applicant.id).with_for_update())
    if account is None or account.role != "patient":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "只有普通账号可以申请医生资格")
    pending = db.scalar(
        select(DoctorApplication.id).where(
            DoctorApplication.account_id == account.id, DoctorApplication.status == "pending",
        )
    )
    if pending is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "已有一份待审核申请")

    application = DoctorApplication(account_id=account.id, **payload.model_dump())
    db.add(application)
    db.flush()
    result = ApplicationInfo.model_validate(application)
    db.commit()
    return result


@router.get(
    "/doctor-applications/me", response_model=list[ApplicationInfo], summary="查看本人的医生资格申请",
)
def list_own_applications(
    account: AuthenticatedAccount, db: DatabaseSession, offset: Offset = 0, limit: Limit = 20,
) -> list[ApplicationInfo]:
    applications = db.scalars(
        select(DoctorApplication)
        .where(DoctorApplication.account_id == account.id)
        .order_by(DoctorApplication.created_at.desc(), DoctorApplication.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return [ApplicationInfo.model_validate(application) for application in applications]


@router.get(
    "/admin/doctor-applications", response_model=list[ApplicationInfo], summary="查看医生资格审核列表",
)
def list_applications(
    _admin: Administrator, db: DatabaseSession,
    application_status: Annotated[ApplicationStatus, Query(alias="status")] = "pending",
    offset: Offset = 0, limit: Limit = 20,
) -> list[ApplicationInfo]:
    applications = db.scalars(
        select(DoctorApplication)
        .where(DoctorApplication.status == application_status)
        .order_by(DoctorApplication.created_at.desc(), DoctorApplication.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return [ApplicationInfo.model_validate(application) for application in applications]


@router.post(
    "/admin/doctor-applications/{application_id}/review",
    response_model=ApplicationInfo, summary="审核医生资格申请",
)
def review_application(
    application_id: UUID, payload: ReviewRequest, admin: Administrator, db: DatabaseSession,
) -> ApplicationInfo:
    # Submission and review both lock the applicant before reading current application state.
    account = db.scalar(
        select(Account)
        .join(DoctorApplication, DoctorApplication.account_id == Account.id)
        .where(DoctorApplication.id == application_id)
        .with_for_update(of=Account)
    )
    if account is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "申请不存在")
    application = db.get(DoctorApplication, application_id)
    if application is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "申请不存在")
    if application.status != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "申请已经审核")

    now = datetime.now(UTC)
    if payload.decision == "approved":
        if account.role != "patient" or account.email_verified_at is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "申请人的账号状态已变化")
        change_account_role(db, account, "doctor", now)
    application.status = payload.decision
    application.reviewed_at = now
    application.reviewed_by = admin.id
    application.review_note = payload.note
    result = ApplicationInfo.model_validate(application)
    db.commit()
    return result
