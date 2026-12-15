import hmac
import logging
import os
import secrets
from datetime import UTC, datetime, timedelta
from math import ceil
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import Field, SecretStr, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.email_delivery import EmailDeliveryError, deliver_verification_code
from app.models import Account, EmailVerificationCode
from app.registration import EmailRequest

router = APIRouter(prefix="/api/v1/auth/email-verification", tags=["账号"])
logger = logging.getLogger(__name__)
code_lifetime = timedelta(minutes=10)
resend_delay = timedelta(seconds=60)
send_window = timedelta(hours=1)
sends_per_window = 5
attempts_per_code = 5
invalid_code_message = "验证码无效、已过期或已使用"


class VerifyEmailRequest(EmailRequest):
    code: Annotated[SecretStr, Field(min_length=6, max_length=6)]

    @field_validator("code")
    @classmethod
    def six_ascii_digits(cls, code: SecretStr) -> SecretStr:
        value = code.get_secret_value()
        if not value.isascii() or not value.isdecimal():
            raise ValueError("验证码必须是六位数字")
        return code


def lock_pending_patient(db: Session, email: str) -> Account | None:
    return db.scalar(
        select(Account)
        .where(Account.email == email, Account.role == "patient", Account.email_verified_at.is_(None))
        .with_for_update()
    )


def digest_code(account_id: UUID, code: str) -> str:
    key = os.getenv("PATHOLOGY_EMAIL_CODE_SECRET", "").encode()
    if len(key) < 32:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "邮箱验证服务配置不完整")
    return hmac.digest(key, account_id.bytes + code.encode("ascii"), "sha256").hex()


def check_send_limits(current: EmailVerificationCode, now: datetime) -> None:
    allowed_at = current.sent_at + resend_delay
    if current.sends_in_window >= sends_per_window:
        allowed_at = max(allowed_at, current.window_started_at + send_window)
    if now < allowed_at:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "验证码发送过于频繁",
            headers={"Retry-After": str(ceil((allowed_at - now).total_seconds()))},
        )


@router.post(
    "/send-code",
    status_code=status.HTTP_202_ACCEPTED,
    responses={429: {"description": "发送过于频繁"}, 503: {"description": "邮件服务不可用"}},
    summary="发送患者邮箱验证码",
)
def send_code(payload: EmailRequest, db: Annotated[Session, Depends(get_session)]) -> dict[str, str]:
    accepted = {"message": "若该邮箱有待验证的患者账号，将发送验证码"}
    account = lock_pending_patient(db, payload.email)
    if account is None:
        return accepted

    now = datetime.now(UTC)
    current = db.get(EmailVerificationCode, account.id)
    if current is not None:
        check_send_limits(current, now)
    else:
        current = EmailVerificationCode(account_id=account.id, window_started_at=now, sends_in_window=0)
        db.add(current)

    if now >= current.window_started_at + send_window:
        current.window_started_at = now
        current.sends_in_window = 0
    code = f"{secrets.randbelow(1_000_000):06d}"
    code_digest = digest_code(account.id, code)
    while code_digest == current.code_digest:
        code = f"{secrets.randbelow(1_000_000):06d}"
        code_digest = digest_code(account.id, code)
    current.code_digest = code_digest
    current.sent_at = now
    current.expires_at = now + code_lifetime
    current.attempts_remaining = attempts_per_code
    current.sends_in_window += 1
    db.flush()

    try:
        deliver_verification_code(account.email, code)
    except EmailDeliveryError as error:
        db.rollback()
        logger.warning("Email delivery failed: %s", error)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "验证码暂时无法发送") from None

    db.commit()
    return accepted


@router.post(
    "/verify",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={400: {"description": invalid_code_message}, 503: {"description": "邮箱验证服务不可用"}},
    summary="验证患者注册邮箱",
)
def verify_email(payload: VerifyEmailRequest, db: Annotated[Session, Depends(get_session)]) -> Response:
    account = lock_pending_patient(db, payload.email)
    if account is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, invalid_code_message)

    now = datetime.now(UTC)
    current = db.get(EmailVerificationCode, account.id)
    if current is None or current.attempts_remaining <= 0 or now >= current.expires_at:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, invalid_code_message)

    submitted_digest = digest_code(account.id, payload.code.get_secret_value())
    if not hmac.compare_digest(current.code_digest, submitted_digest):
        current.attempts_remaining -= 1
        db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, invalid_code_message)

    account.email_verified_at = now
    db.delete(current)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
