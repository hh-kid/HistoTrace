from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select

from app.authentication import (
    AuthenticatedSession,
    DatabaseSession,
    LockedSessionAccount,
    revoke_account_sessions,
)
from app.models import AccountSession
from app.security_events import record_security_event

router = APIRouter(prefix="/api/v1/auth/sessions", tags=["登录会话"])


class SessionInfo(BaseModel):
    id: UUID
    user_agent: str | None
    token_type: Literal["bearer", "DPoP"]
    created_at: datetime
    expires_at: datetime
    is_current: bool


@router.get("", response_model=list[SessionInfo], summary="查看当前账号的活跃会话")
def list_sessions(
    identity: AuthenticatedSession, db: DatabaseSession,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[SessionInfo]:
    sessions = db.scalars(
        select(AccountSession)
        .where(
            AccountSession.account_id == identity.account.id,
            AccountSession.revoked_at.is_(None),
            func.coalesce(AccountSession.absolute_expires_at, AccountSession.expires_at) > datetime.now(UTC),
            func.coalesce(AccountSession.role_at_login, "patient") == identity.account.role,
        )
        .order_by(
            (AccountSession.id == identity.session_id).desc(),
            AccountSession.created_at.desc(),
            AccountSession.id.desc(),
        )
        .offset(offset)
        .limit(limit)
    )
    return [
        SessionInfo(
            id=session.id,
            user_agent=session.user_agent,
            token_type="DPoP" if session.dpop_thumbprint else "bearer",
            created_at=session.created_at,
            expires_at=session.absolute_expires_at or session.expires_at,
            is_current=session.id == identity.session_id,
        )
        for session in sessions
    ]


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, summary="退出当前账号的所有会话")
def logout_all(
    account: LockedSessionAccount, db: DatabaseSession, request: Request, identity: AuthenticatedSession,
) -> Response:
    revoke_account_sessions(db, account.id, datetime.now(UTC), reason="logout_all")
    record_security_event(db, "logout_all", request, account_id=account.id, session_id=identity.session_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "no-store"})


@router.delete(
    "/{session_id}", status_code=status.HTTP_204_NO_CONTENT, summary="退出当前账号的指定会话",
    responses={404: {"description": "会话不存在"}},
)
def logout_session(session_id: UUID, account: LockedSessionAccount, db: DatabaseSession, request: Request) -> Response:
    session = db.scalar(
        select(AccountSession)
        .where(AccountSession.id == session_id, AccountSession.account_id == account.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "会话不存在")
    if session.revoked_at is None:
        session.revoked_at = datetime.now(UTC)
        session.revocation_reason = "logout_session"
        record_security_event(db, "logout_session", request, account_id=account.id, session_id=session.id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "no-store"})
