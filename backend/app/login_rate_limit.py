import hashlib
import secrets
from datetime import datetime, timedelta
from math import ceil

from fastapi import HTTPException, Request, status
from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import LoginAttemptWindow
from app.security_events import LimitScope

window_duration = timedelta(minutes=10)
account_limit = 5
source_limit = 30

AttemptReservation = tuple[str, datetime]


class LoginRateLimited(HTTPException):
    def __init__(self, scope: LimitScope, key: str, expires_at: datetime, wait_seconds: int):
        super().__init__(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "登录尝试过于频繁，请稍后再试",
            headers={"Retry-After": str(wait_seconds), "Cache-Control": "no-store"},
        )
        self.scope = scope
        self.dedup_key = hashlib.sha256(f"{key}:{expires_at.timestamp()}".encode("ascii")).hexdigest()


def reserve_slot(db: Session, scope: LimitScope, identifier: str, limit: int) -> AttemptReservation:
    key = hashlib.sha256(f"{scope}:{identifier}".encode("utf-8")).hexdigest()
    expires_at = func.clock_timestamp() + window_duration
    window_expired = LoginAttemptWindow.expires_at <= func.clock_timestamp()
    statement = insert(LoginAttemptWindow).values(key_digest=key, attempt_count=1, expires_at=expires_at)
    reserved_until = db.scalar(
        statement.on_conflict_do_update(
            index_elements=[LoginAttemptWindow.key_digest],
            set_={
                "attempt_count": case((window_expired, 1), else_=LoginAttemptWindow.attempt_count + 1),
                "expires_at": case((window_expired, expires_at), else_=LoginAttemptWindow.expires_at),
            },
            where=or_(window_expired, LoginAttemptWindow.attempt_count < limit),
        ).returning(LoginAttemptWindow.expires_at)
    )
    if reserved_until is None:
        existing_expiry, now = db.execute(
            select(LoginAttemptWindow.expires_at, func.clock_timestamp())
            .where(LoginAttemptWindow.key_digest == key)
        ).one()
        wait_seconds = max(1, ceil((existing_expiry - now).total_seconds()))
        raise LoginRateLimited(scope, key, existing_expiry, wait_seconds)
    return key, reserved_until


def reserve_login_attempt(email: str, request: Request) -> tuple[AttemptReservation, AttemptReservation]:
    source = request.client.host if request.client is not None else "unknown"
    # Reserve both slots before running Argon2. One rejected slot rolls back the other.
    with SessionLocal.begin() as db:
        source_slot = reserve_slot(db, "source", source, source_limit)
        account_slot = reserve_slot(db, "account", email, account_limit)
        if secrets.randbelow(64) == 0:
            expired = (
                select(LoginAttemptWindow.key_digest)
                .where(LoginAttemptWindow.expires_at <= func.clock_timestamp())
                .order_by(LoginAttemptWindow.expires_at)
                .limit(128)
                .with_for_update(skip_locked=True)
            )
            db.execute(
                delete(LoginAttemptWindow).where(LoginAttemptWindow.key_digest.in_(expired))
                .execution_options(synchronize_session=False)
            )
    return source_slot, account_slot


def release_login_attempt(db: Session, reservations: tuple[AttemptReservation, AttemptReservation]) -> None:
    for key, reserved_until in reservations:
        db.execute(
            update(LoginAttemptWindow)
            .where(
                LoginAttemptWindow.key_digest == key,
                LoginAttemptWindow.expires_at == reserved_until,
                LoginAttemptWindow.attempt_count > 0,
            )
            .values(attempt_count=LoginAttemptWindow.attempt_count - 1)
        )
