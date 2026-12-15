from ipaddress import ip_address
from typing import Literal
from uuid import UUID

from fastapi import Request
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import SecurityEvent

EventType = Literal[
    "login_succeeded", "login_failed", "login_throttled", "refresh_reuse",
    "password_reset", "password_changed", "logout", "logout_session", "logout_all",
]
LimitScope = Literal["account", "source"]

event_actions = {
    "login_succeeded": "session_created",
    "login_failed": "login_rejected",
    "login_throttled": "login_blocked",
    "refresh_reuse": "session_revoked",
    "password_reset": "password_updated_and_sessions_revoked",
    "password_changed": "password_updated_and_sessions_revoked",
    "logout": "session_revoked",
    "logout_session": "session_revoked",
    "logout_all": "all_sessions_revoked",
}


def record_security_event(
    db: Session, event_type: EventType, request: Request, *,
    account_id: UUID | None = None, session_id: UUID | None = None,
    limit_scope: LimitScope | None = None, dedup_key: str | None = None,
) -> None:
    source_ip = None
    if request.client is not None:
        try:
            source_ip = str(ip_address(request.client.host.split("%", 1)[0]))
        except ValueError:
            pass

    statement = insert(SecurityEvent).values(
        event_type=event_type, account_id=account_id, session_id=session_id,
        source_ip=source_ip, limit_scope=limit_scope, dedup_key=dedup_key,
    )
    if dedup_key is not None:
        statement = statement.on_conflict_do_nothing(constraint="uq_security_events_dedup_key")
    db.execute(statement)
