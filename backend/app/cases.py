from datetime import UTC, date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints
from sqlalchemy import Select, or_, select
from sqlalchemy.orm import Session

from app.authentication import AuthenticatedAccount, DatabaseSession, LockedSessionAccount
from app.case_audit import record_case_audit
from app.models import Account, CaseDoctorGrant, CaseRecord, DoctorApplication
from app.registration import EmailRequest

router = APIRouter(prefix="/api/v1/cases", tags=["病例与医生授权"])

Offset = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=100)]
UtcDatetime = Annotated[datetime, AfterValidator(lambda value: value.astimezone(UTC))]
non_null_text = r"^[^\x00]+$"


class CaseInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=non_null_text)
    ]
    original_hospital: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=non_null_text)
    ]
    visit_date: date


class CaseInfo(CaseInput):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    visit_date: date | None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class DoctorGrantInfo(BaseModel):
    doctor_id: UUID
    doctor_email: str
    granted_at: UtcDatetime
    profile: "DoctorProfile | None" = None


class DoctorSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doctor_id: UUID


class DoctorProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    full_name: str
    hospital: str
    department: str


class DoctorDirectoryEntry(DoctorProfile, DoctorSelection):
    pass


def latest_approved_profile():
    return (
        select(DoctorApplication.id)
        .where(DoctorApplication.account_id == Account.id, DoctorApplication.status == "approved")
        .order_by(DoctorApplication.reviewed_at.desc(), DoctorApplication.id.desc())
        .limit(1)
        .correlate(Account)
        .scalar_subquery()
    )


def eligible_doctors() -> Select[tuple[Account]]:
    approved = (
        select(DoctorApplication.id)
        .where(DoctorApplication.account_id == Account.id, DoctorApplication.status == "approved")
        .correlate(Account)
        .exists()
    )
    return select(Account).where(Account.role == "doctor", Account.email_verified_at.is_not(None), approved)


def require_patient(role: str) -> None:
    if role != "patient":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "需要患者账号")


def case_not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "病例不存在", headers={"Cache-Control": "no-store"})


def owned_case(db: Session, case_id: UUID, patient_id: UUID, *, lock: bool = False) -> CaseRecord:
    query = select(CaseRecord).where(CaseRecord.id == case_id, CaseRecord.patient_id == patient_id)
    if lock:
        query = query.with_for_update()
    record = db.scalar(query)
    if record is None:
        raise case_not_found()
    return record


def accessible_cases(account_id: UUID, role: str) -> Select[tuple[CaseRecord]]:
    query = select(CaseRecord)
    if role == "patient":
        return query.where(CaseRecord.patient_id == account_id)
    if role == "doctor":
        eligible = eligible_doctors().where(Account.id == account_id).exists()
        return query.join(CaseDoctorGrant, CaseDoctorGrant.case_id == CaseRecord.id).where(
            CaseDoctorGrant.doctor_id == account_id, CaseDoctorGrant.revoked_at.is_(None), eligible,
        )
    raise HTTPException(status.HTTP_403_FORBIDDEN, "需要患者或医生账号")


def lock_doctor_case(db: Session, case_id: UUID, doctor_id: UUID, role: str) -> CaseRecord:
    if role != "doctor":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "需要医生账号")
    allowed = accessible_cases(doctor_id, role).where(CaseRecord.id == case_id)
    if db.scalar(allowed.with_for_update(of=CaseRecord)) is None:
        raise case_not_found()
    # Re-read authorization in a new statement after any wait on the case lock.
    record = db.scalar(allowed)
    if record is None:
        raise case_not_found()
    return record


@router.post("", response_model=CaseInfo, status_code=status.HTTP_201_CREATED, summary="创建病例")
def create_case(payload: CaseInput, account: LockedSessionAccount, db: DatabaseSession) -> CaseInfo:
    require_patient(account.role)
    record = CaseRecord(patient_id=account.id, **payload.model_dump())
    db.add(record)
    db.flush()
    result = CaseInfo.model_validate(record)
    db.commit()
    return result


@router.get("", response_model=list[CaseInfo], summary="查看本人可访问的病例")
def list_cases(
    account: AuthenticatedAccount, db: DatabaseSession, offset: Offset = 0, limit: Limit = 20,
) -> list[CaseInfo]:
    records = db.scalars(
        accessible_cases(account.id, account.role)
        .order_by(CaseRecord.created_at.desc(), CaseRecord.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return [CaseInfo.model_validate(record) for record in records]


@router.get("/{case_id}", response_model=CaseInfo, summary="查看病例详情")
def get_case(case_id: UUID, account: AuthenticatedAccount, db: DatabaseSession) -> CaseInfo:
    record = db.scalar(accessible_cases(account.id, account.role).where(CaseRecord.id == case_id))
    if record is None:
        raise case_not_found()
    return CaseInfo.model_validate(record)


@router.put("/{case_id}", response_model=CaseInfo, summary="更新本人病例的基本信息")
def update_case(case_id: UUID, payload: CaseInput, account: LockedSessionAccount, db: DatabaseSession) -> CaseInfo:
    require_patient(account.role)
    record = owned_case(db, case_id, account.id, lock=True)
    record.review_reason = payload.review_reason
    record.original_hospital = payload.original_hospital
    record.visit_date = payload.visit_date
    record.updated_at = datetime.now(UTC)
    result = CaseInfo.model_validate(record)
    db.commit()
    return result


@router.get("/{case_id}/doctors", response_model=list[DoctorDirectoryEntry], summary="查找可授权的医生")
def list_eligible_doctors(
    case_id: UUID, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
    q: Annotated[str, Query(max_length=160)] = "",
    offset: Offset = 0, limit: Annotated[int, Query(ge=1, le=30)] = 12,
) -> list[DoctorDirectoryEntry]:
    require_patient(account.role)
    owned_case(db, case_id, account.id)
    response.headers["Cache-Control"] = "private, no-store"
    query = eligible_doctors().with_only_columns(Account.id, DoctorApplication).join(
        DoctorApplication, DoctorApplication.id == latest_approved_profile(),
    )
    for term in q.split():
        query = query.where(or_(
            DoctorApplication.full_name.icontains(term, autoescape=True),
            DoctorApplication.hospital.icontains(term, autoescape=True),
            DoctorApplication.department.icontains(term, autoescape=True),
        ))
    rows = db.execute(
        query.order_by(DoctorApplication.hospital, DoctorApplication.department, DoctorApplication.full_name, Account.id)
        .offset(offset).limit(limit)
    )
    return [
        DoctorDirectoryEntry(doctor_id=doctor_id, **DoctorProfile.model_validate(profile).model_dump())
        for doctor_id, profile in rows
    ]


@router.post("/{case_id}/doctor-grants", response_model=DoctorGrantInfo, summary="授权指定医生")
def grant_case_access(
    case_id: UUID, payload: DoctorSelection | EmailRequest, account: LockedSessionAccount, db: DatabaseSession,
) -> DoctorGrantInfo:
    require_patient(account.role)
    owned_case(db, case_id, account.id, lock=True)
    match = Account.id == payload.doctor_id if isinstance(payload, DoctorSelection) else Account.email == payload.email
    selected = db.execute(eligible_doctors().add_columns(DoctorApplication).join(
        DoctorApplication, DoctorApplication.id == latest_approved_profile(),
    ).where(match)).one_or_none()
    if selected is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "未找到可授权的医生")
    doctor, profile = selected

    grant = db.get(CaseDoctorGrant, (case_id, doctor.id))
    if grant is None or grant.revoked_at is not None:
        if grant is None:
            grant = CaseDoctorGrant(case_id=case_id, doctor_id=doctor.id)
            db.add(grant)
        grant.granted_at = datetime.now(UTC)
        grant.revoked_at = None
        record_case_audit(
            db, "doctor_access_granted", actor_id=account.id, actor_role=account.role,
            case_id=case_id, doctor_id=doctor.id,
        )
    result = DoctorGrantInfo(
        doctor_id=doctor.id, doctor_email=doctor.email, granted_at=grant.granted_at,
        profile=DoctorProfile.model_validate(profile),
    )
    db.commit()
    return result


@router.get("/{case_id}/doctor-grants", response_model=list[DoctorGrantInfo], summary="查看病例的医生授权")
def list_case_grants(
    case_id: UUID, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> list[DoctorGrantInfo]:
    require_patient(account.role)
    owned_case(db, case_id, account.id)
    grants = db.execute(
        select(CaseDoctorGrant, Account.email, DoctorApplication)
        .join(Account, Account.id == CaseDoctorGrant.doctor_id)
        .outerjoin(DoctorApplication, DoctorApplication.id == latest_approved_profile())
        .where(CaseDoctorGrant.case_id == case_id, CaseDoctorGrant.revoked_at.is_(None))
        .order_by(CaseDoctorGrant.granted_at.desc(), CaseDoctorGrant.doctor_id)
        .offset(offset)
        .limit(limit)
    )
    return [
        DoctorGrantInfo(
            doctor_id=grant.doctor_id, doctor_email=email, granted_at=grant.granted_at,
            profile=DoctorProfile.model_validate(profile) if profile else None,
        )
        for grant, email, profile in grants
    ]


@router.delete(
    "/{case_id}/doctor-grants/{doctor_id}", status_code=status.HTTP_204_NO_CONTENT, summary="撤回医生授权",
)
def revoke_case_access(case_id: UUID, doctor_id: UUID, account: LockedSessionAccount, db: DatabaseSession) -> Response:
    require_patient(account.role)
    owned_case(db, case_id, account.id, lock=True)
    grant = db.get(CaseDoctorGrant, (case_id, doctor_id))
    if grant is not None and grant.revoked_at is None:
        grant.revoked_at = datetime.now(UTC)
        record_case_audit(
            db, "doctor_access_revoked", actor_id=account.id, actor_role=account.role,
            case_id=case_id, doctor_id=doctor_id,
        )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "no-store"})
