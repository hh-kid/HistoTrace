import hmac
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication import (
    AuthenticatedSession,
    DatabaseSession,
    LockedSessionAccount,
    revoke_account_sessions,
    token_digest,
    token_pattern,
)
from app.db import SessionLocal
from app.email_delivery import EmailDeliveryError, deliver_password_reset_token
from app.models import Account, PasswordReset
from app.registration import EmailRequest, NewPassword, password_hasher
from app.security_events import record_security_event

router = APIRouter(prefix="/api/v1/auth", tags=["账号"])
logger = logging.getLogger(__name__)
valid_minutes = 15
resend_delay = timedelta(minutes=1)
send_window = timedelta(hours=1)
sends_per_window = 5
invalid_token = "重置凭证无效、已过期或已使用"


class ResetPasswordRequest(EmailRequest):
    token: Annotated[SecretStr, Field(min_length=43, max_length=43)]
    new_password: NewPassword


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: Annotated[SecretStr, Field(min_length=1, max_length=128)]
    new_password: NewPassword


def update_password(
    db: Session, account: Account, new_password: str, reset: PasswordReset | None, request: Request,
    *, reason: Literal["password_reset", "password_changed"], session_id: UUID | None = None,
) -> Response:
    account.password_hash = password_hasher.hash(new_password)
    now = datetime.now(UTC)
    if reset is not None and reset.used_at is None:
        reset.used_at = now
    revoke_account_sessions(db, account.id, now, reason=reason)
    record_security_event(db, reason, request, account_id=account.id, session_id=session_id)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": "no-store"})


def lock_verified_account(db: Session, email: str) -> Account | None:
    return db.scalar(
        select(Account)
        .where(Account.email == email, Account.email_verified_at.is_not(None))
        .with_for_update()
    )


def send_reset_email(email: str) -> None:
    with SessionLocal.begin() as db:
        account = lock_verified_account(db, email)
        if account is None:
            return
        now = datetime.now(UTC)
        reset = db.get(PasswordReset, account.id)
        if reset is None:
            reset = PasswordReset(account_id=account.id, window_started_at=now, sends_in_window=0)
            db.add(reset)
        elif now < reset.sent_at + resend_delay:
            return

        if now >= reset.window_started_at + send_window:
            reset.window_started_at = now
            reset.sends_in_window = 0
        if reset.sends_in_window >= sends_per_window:
            return

        token = secrets.token_urlsafe(32)
        reset.token_digest = token_digest(token)
        reset.expires_at = now + timedelta(minutes=valid_minutes)
        reset.used_at = None
        reset.sent_at = now
        reset.sends_in_window += 1

    try:
        deliver_password_reset_token(email, token, valid_minutes)
    except EmailDeliveryError:
        logger.warning("Password reset email delivery failed")


@router.post("/password-reset/request", status_code=status.HTTP_202_ACCEPTED, summary="申请密码重置凭证")
def request_password_reset(payload: EmailRequest, background: BackgroundTasks) -> dict[str, str]:
    background.add_task(send_reset_email, payload.email)
    return {"message": "如果该邮箱对应已验证账号，将发送密码重置邮件"}


@router.post(
    "/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT,
    responses={400: {"description": invalid_token}}, summary="使用一次性凭证重置密码",
)
def confirm_password_reset(payload: ResetPasswordRequest, db: DatabaseSession, request: Request) -> Response:
    token = payload.token.get_secret_value()
    if not token_pattern.fullmatch(token):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, invalid_token)
    account = lock_verified_account(db, payload.email)
    if account is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, invalid_token)

    reset = db.get(PasswordReset, account.id)
    now = datetime.now(UTC)
    if (
        reset is None
        or reset.used_at is not None
        or reset.expires_at <= now
        or not hmac.compare_digest(reset.token_digest, token_digest(token))
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, invalid_token)

    return update_password(
        db, account, payload.new_password.get_secret_value(), reset, request, reason="password_reset",
    )


@router.post(
    "/change-password", status_code=status.HTTP_204_NO_CONTENT, summary="登录后修改密码",
    responses={
        400: {"description": "当前密码错误或新密码与当前密码相同"},
        401: {"description": "登录凭证无效或已过期"},
    },
)
def change_password(
    payload: ChangePasswordRequest, account: LockedSessionAccount, db: DatabaseSession,
    request: Request, identity: AuthenticatedSession,
) -> Response:
    current = payload.current_password.get_secret_value()
    new = payload.new_password.get_secret_value()
    try:
        password_hasher.verify(account.password_hash, current)
    except (VerificationError, InvalidHashError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "当前密码错误") from None
    if new == current:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "新密码不能与当前密码相同")

    reset = db.get(PasswordReset, account.id)
    return update_password(
        db, account, new, reset, request, reason="password_changed", session_id=identity.session_id,
    )
