import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.security.utils import get_authorization_scheme_param
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.db import get_session
from app.dpop import accept_proof, invalid_proof, max_clock_skew
from app.login_rate_limit import LoginRateLimited, release_login_attempt, reserve_login_attempt
from app.models import Account, AccountSession, DPoPProof, RefreshToken
from app.registration import EmailRequest, password_hasher
from app.security_events import record_security_event

router = APIRouter(prefix="/api/v1/auth", tags=["账号"])
bearer = HTTPBearer(scheme_name="SessionToken", bearerFormat="opaque", auto_error=False)
session_lifetime = timedelta(hours=8)
access_lifetime = timedelta(minutes=15)
token_pattern = re.compile(r"[A-Za-z0-9_-]{43}")
dummy_password_hash = password_hasher.hash(secrets.token_urlsafe(32))

DatabaseSession = Annotated[Session, Depends(get_session)]


class LoginRequest(EmailRequest):
    password: Annotated[SecretStr, Field(min_length=1, max_length=128)]


class AccountInfo(BaseModel):
    id: UUID
    email: str
    role: Literal["patient", "doctor", "admin"]
    email_verified_at: datetime


@dataclass(frozen=True)
class AccountIdentity:
    account: AccountInfo
    session_id: UUID


class RefreshRequest(BaseModel):
    refresh_token: Annotated[SecretStr, Field(min_length=43, max_length=43)]


class SessionTokens(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer", "DPoP"]
    expires_at: datetime
    session_expires_at: datetime


class LoginResponse(SessionTokens):
    account: AccountInfo


def unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status.HTTP_401_UNAUTHORIZED, detail, headers={"WWW-Authenticate": "Bearer"}
    )


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def change_account_role(
    db: Session, account: Account, role: Literal["doctor", "admin"], now: datetime,
) -> None:
    account.role = role
    revoke_account_sessions(db, account.id, now, reason="role_changed")


def revoke_account_sessions(db: Session, account_id: UUID, now: datetime, *, reason: str) -> None:
    db.execute(
        update(AccountSession)
        .where(AccountSession.account_id == account_id, AccountSession.revoked_at.is_(None))
        .values(revoked_at=now, revocation_reason=reason)
    )


def issue_tokens(
    session: AccountSession, deadline: datetime, now: datetime, db: Session
) -> SessionTokens:
    access_token = secrets.token_urlsafe(32)
    refresh_token = secrets.token_urlsafe(32)
    session.token_digest = token_digest(access_token)
    session.expires_at = min(now + access_lifetime, deadline)
    db.flush()
    db.add(RefreshToken(token_digest=token_digest(refresh_token), session_id=session.id))
    return SessionTokens(
        access_token=access_token, refresh_token=refresh_token,
        token_type="DPoP" if session.dpop_thumbprint else "bearer",
        expires_at=session.expires_at, session_expires_at=deadline.astimezone(UTC),
    )


def read_session_token(
    request: Request,
    _bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> tuple[str, str]:
    headers = request.headers.getlist("Authorization")
    if len(headers) != 1:
        raise unauthorized("需要有效的登录凭证")
    scheme, token = get_authorization_scheme_param(headers[0])
    if scheme.lower() not in ("bearer", "dpop") or not token_pattern.fullmatch(token):
        raise unauthorized("需要有效的登录凭证")
    return scheme.lower(), token


SessionCredential = Annotated[tuple[str, str], Depends(read_session_token)]


def require_session_proof(
    session: AccountSession, request: Request, db: Session, credential: tuple[str, str]
) -> None:
    scheme, token = credential
    if session.dpop_thumbprint:
        if scheme != "dpop":
            raise invalid_proof()
        accept_proof(request, db, expected_thumbprint=session.dpop_thumbprint, access_token=token)
    elif scheme != "bearer":
        raise unauthorized("需要有效的登录凭证")


@router.post(
    "/login",
    response_model=LoginResponse,
    responses={
        401: {"description": "邮箱或密码错误"},
        403: {"description": "邮箱待验证"},
        429: {
            "description": "登录尝试过于频繁",
            "headers": {"Retry-After": {"description": "可再次尝试登录前的等待秒数", "schema": {"type": "integer"}}},
        },
    },
    summary="使用邮箱和密码登录",
)
def login(payload: LoginRequest, db: DatabaseSession, request: Request, response: Response) -> LoginResponse:
    try:
        attempt = reserve_login_attempt(payload.email, request)
    except LoginRateLimited as error:
        account_id = None
        if error.scope == "account":
            account_id = db.scalar(select(Account.id).where(Account.email == payload.email))
        record_security_event(
            db, "login_throttled", request, account_id=account_id,
            limit_scope=error.scope, dedup_key=error.dedup_key,
        )
        db.commit()
        raise
    account = db.scalar(select(Account).where(Account.email == payload.email))
    password_hash = account.password_hash if account else dummy_password_hash
    try:
        password_hasher.verify(password_hash, payload.password.get_secret_value())
    except (VerificationError, InvalidHashError):
        record_security_event(db, "login_failed", request, account_id=account.id if account else None)
        db.commit()
        raise unauthorized("邮箱或密码错误") from None
    if account is None:
        raise unauthorized("邮箱或密码错误")
    # Finish login against the current account state and serialize it with role changes.
    account = db.scalar(
        select(Account).where(Account.id == account.id)
        .with_for_update(read=True, key_share=True)
        .execution_options(populate_existing=True)
    )
    if account is None or account.password_hash != password_hash:
        raise unauthorized("邮箱或密码错误")
    if account.email_verified_at is None:
        release_login_attempt(db, attempt)
        db.commit()
        raise HTTPException(status.HTTP_403_FORBIDDEN, "请先验证邮箱")

    now = datetime.now(UTC)
    deadline = now + session_lifetime
    thumbprint = None
    if "DPoP" in request.headers:
        db.execute(delete(DPoPProof).where(DPoPProof.expires_at <= now - max_clock_skew))
        thumbprint = accept_proof(request, db)
    db.execute(
        delete(AccountSession).where(
            AccountSession.account_id == account.id,
            func.coalesce(AccountSession.absolute_expires_at, AccountSession.expires_at) <= now,
        )
    )
    user_agent_header = request.headers.get("User-Agent", "")[:512]
    user_agent = "".join(character for character in user_agent_header if character.isprintable()).strip()
    session = AccountSession(
        account_id=account.id, created_at=now, absolute_expires_at=deadline,
        dpop_thumbprint=thumbprint, role_at_login=account.role,
        user_agent=user_agent or None,
    )
    db.add(session)
    tokens = issue_tokens(session, deadline, now, db)
    result = LoginResponse(
        **tokens.model_dump(),
        account=AccountInfo(
            id=account.id, email=account.email, role=account.role,
            email_verified_at=account.email_verified_at,
        ),
    )
    record_security_event(db, "login_succeeded", request, account_id=account.id, session_id=session.id)
    release_login_attempt(db, attempt)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return result


@router.post(
    "/refresh", response_model=SessionTokens,
    responses={401: {"description": "刷新凭证无效、已过期或会话已撤销"}},
    summary="一次性刷新登录凭证",
)
def refresh(payload: RefreshRequest, db: DatabaseSession, request: Request, response: Response) -> SessionTokens:
    token = payload.refresh_token.get_secret_value()
    rejected = "刷新凭证无效或会话已失效，请重新登录"
    if not token_pattern.fullmatch(token):
        raise unauthorized(rejected)
    digest = token_digest(token)
    # All refreshes for a session acquire the same row lock before reading token state.
    session = db.scalar(
        select(AccountSession)
        .join(RefreshToken, RefreshToken.session_id == AccountSession.id)
        .where(RefreshToken.token_digest == digest)
        .with_for_update(of=AccountSession)
    )
    now = datetime.now(UTC)
    if (
        session is None
        or session.revoked_at is not None
        or session.absolute_expires_at is None
        or session.absolute_expires_at <= now
    ):
        raise unauthorized(rejected)

    previous_token = db.get(RefreshToken, digest)
    if previous_token is None:
        raise unauthorized(rejected)
    if session.dpop_thumbprint:
        accept_proof(request, db, expected_thumbprint=session.dpop_thumbprint)
    if previous_token.used_at is not None:
        session.revoked_at = now
        session.revocation_reason = "refresh_reuse"
        record_security_event(db, "refresh_reuse", request, account_id=session.account_id, session_id=session.id)
        db.commit()
        raise unauthorized(rejected)

    account = db.get(Account, session.account_id)
    if (
        account is None
        or account.email_verified_at is None
        or account.role != (session.role_at_login or "patient")
    ):
        raise unauthorized(rejected)

    previous_token.used_at = now
    tokens = issue_tokens(session, session.absolute_expires_at, now, db)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return tokens


def authenticate_session(
    db: DatabaseSession, credential: SessionCredential, request: Request, response: Response,
) -> AccountIdentity:
    result = db.execute(
        select(Account, AccountSession)
        .join(AccountSession, AccountSession.account_id == Account.id)
        .where(
            AccountSession.token_digest == token_digest(credential[1]),
            AccountSession.expires_at > datetime.now(UTC),
            AccountSession.revoked_at.is_(None),
            Account.email_verified_at.is_not(None),
            Account.role == func.coalesce(AccountSession.role_at_login, "patient"),
        )
    ).one_or_none()
    if result is None:
        raise unauthorized("登录凭证无效或已过期")
    account, session = result
    require_session_proof(session, request, db, credential)
    identity = AccountIdentity(
        account=AccountInfo(
            id=account.id, email=account.email, role=account.role,
            email_verified_at=account.email_verified_at,
        ),
        session_id=session.id,
    )
    if session.dpop_thumbprint:
        db.commit()
    response.headers["Cache-Control"] = "no-store"
    return identity


AuthenticatedSession = Annotated[AccountIdentity, Depends(authenticate_session)]


def authenticate_account(identity: AuthenticatedSession) -> AccountInfo:
    return identity.account


AuthenticatedAccount = Annotated[AccountInfo, Depends(authenticate_account)]


def require_admin(account: AuthenticatedAccount) -> AccountInfo:
    if account.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "需要管理员权限")
    return account


Administrator = Annotated[AccountInfo, Depends(require_admin)]


def lock_session_account(
    identity: AuthenticatedSession, credential: SessionCredential, db: DatabaseSession,
) -> Account:
    # Acquire the account lock first to serialize session revocation with login and password changes.
    account = db.scalar(
        select(Account)
        .where(Account.id == identity.account.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if account is None or account.email_verified_at is None:
        raise unauthorized("登录凭证无效或已过期")

    session = db.scalar(
        select(AccountSession)
        .where(
            AccountSession.id == identity.session_id,
            AccountSession.account_id == account.id,
            AccountSession.token_digest == token_digest(credential[1]),
            AccountSession.revoked_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        session is None
        or session.expires_at <= datetime.now(UTC)
        or account.role != (session.role_at_login or "patient")
    ):
        raise unauthorized("登录凭证无效或已过期")
    return account


LockedSessionAccount = Annotated[Account, Depends(lock_session_account)]


@router.get(
    "/me", response_model=AccountInfo,
    responses={401: {"description": "登录凭证无效或已过期"}},
    summary="查询当前账号",
)
def current_account(account: AuthenticatedAccount) -> AccountInfo:
    return account


@router.post(
    "/logout", status_code=status.HTTP_204_NO_CONTENT,
    responses={401: {"description": "登录凭证缺失或格式错误"}},
    summary="退出当前会话",
)
def logout(db: DatabaseSession, credential: SessionCredential, request: Request) -> Response:
    session = db.scalar(
        select(AccountSession)
        .where(AccountSession.token_digest == token_digest(credential[1]), AccountSession.revoked_at.is_(None))
        .with_for_update()
    )
    if session is not None:
        require_session_proof(session, request, db, credential)
        session.revoked_at = datetime.now(UTC)
        session.revocation_reason = "logout"
        record_security_event(db, "logout", request, account_id=session.account_id, session_id=session.id)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
