from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select

from app.authentication import Administrator, DatabaseSession
from app.models import SecurityEvent
from app.security_events import EventType, LimitScope, event_actions

router = APIRouter(prefix="/api/v1/admin/security-events", tags=["安全事件"])


class SecurityEventInfo(BaseModel):
    id: UUID
    occurred_at: datetime
    event_type: EventType
    action: str
    account_id: UUID | None
    session_id: UUID | None
    source_ip: str | None
    limit_scope: LimitScope | None


@router.get(
    "", response_model=list[SecurityEventInfo], summary="查询账号安全事件",
    responses={
        400: {"description": "查询时间范围无效"},
        401: {"description": "需要登录"},
        403: {"description": "需要管理员权限"},
    },
)
def list_security_events(
    _admin: Administrator, db: DatabaseSession,
    account_id: UUID | None = None, event_type: EventType | None = None,
    start_at: AwareDatetime | None = None, end_at: AwareDatetime | None = None,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SecurityEventInfo]:
    if start_at is not None and end_at is not None and start_at >= end_at:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "开始时间须早于结束时间")

    statement = select(SecurityEvent)
    if account_id is not None:
        statement = statement.where(SecurityEvent.account_id == account_id)
    if event_type is not None:
        statement = statement.where(SecurityEvent.event_type == event_type)
    if start_at is not None:
        statement = statement.where(SecurityEvent.occurred_at >= start_at)
    if end_at is not None:
        statement = statement.where(SecurityEvent.occurred_at < end_at)

    records = db.scalars(
        statement.order_by(SecurityEvent.occurred_at.desc(), SecurityEvent.id.desc()).offset(offset).limit(limit)
    )
    return [
        SecurityEventInfo(
            id=record.id, occurred_at=record.occurred_at, event_type=record.event_type,
            action=event_actions[record.event_type], account_id=record.account_id,
            session_id=record.session_id, source_ip=record.source_ip, limit_scope=record.limit_scope,
        )
        for record in records
    ]
