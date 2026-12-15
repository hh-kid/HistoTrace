from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import AwareDatetime, BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication import Administrator, DatabaseSession
from app.models import CaseAuditEvent


router = APIRouter(prefix="/api/v1/admin/case-audit-events", tags=["病例访问审计"])

CaseAuditType = Literal[
    "document_preview_requested", "document_download_requested", "document_text_read", "document_rows_read",
    "doctor_access_granted", "doctor_access_revoked",
]


class CaseAuditInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    occurred_at: AwareDatetime
    event_type: CaseAuditType
    actor_id: UUID
    actor_role: Literal["patient", "doctor"]
    case_id: UUID
    document_id: UUID | None
    version: int | None
    doctor_id: UUID | None


def record_case_audit(
    db: Session, event_type: CaseAuditType, *, actor_id: UUID, actor_role: str, case_id: UUID,
    document_id: UUID | None = None, version: int | None = None, doctor_id: UUID | None = None,
) -> None:
    db.add(CaseAuditEvent(
        event_type=event_type, actor_id=actor_id, actor_role=actor_role, case_id=case_id,
        document_id=document_id, version=version, doctor_id=doctor_id,
    ))


@router.get("", response_model=list[CaseAuditInfo], summary="查询病例访问审计记录")
def list_case_audit_events(
    _admin: Administrator, db: DatabaseSession, response: Response,
    case_id: UUID | None = None, actor_id: UUID | None = None, event_type: CaseAuditType | None = None,
    start_at: AwareDatetime | None = None, end_at: AwareDatetime | None = None,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[CaseAuditInfo]:
    if start_at is not None and end_at is not None and start_at >= end_at:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "开始时间须早于结束时间")

    statement = select(CaseAuditEvent)
    if case_id is not None:
        statement = statement.where(CaseAuditEvent.case_id == case_id)
    if actor_id is not None:
        statement = statement.where(CaseAuditEvent.actor_id == actor_id)
    if event_type is not None:
        statement = statement.where(CaseAuditEvent.event_type == event_type)
    if start_at is not None:
        statement = statement.where(CaseAuditEvent.occurred_at >= start_at)
    if end_at is not None:
        statement = statement.where(CaseAuditEvent.occurred_at < end_at)
    events = db.scalars(
        statement.order_by(CaseAuditEvent.occurred_at.desc(), CaseAuditEvent.id.desc()).offset(offset).limit(limit)
    )
    response.headers["Cache-Control"] = "private, no-store"
    return [CaseAuditInfo.model_validate(event) for event in events]
