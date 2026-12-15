from string import ascii_lowercase, ascii_uppercase
from typing import Annotated, Literal
from uuid import UUID

from argon2 import PasswordHasher
from argon2.profiles import RFC_9106_LOW_MEMORY
from fastapi import APIRouter, Depends, HTTPException, status
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import EMAIL_UNIQUE_CONSTRAINT, Account

router = APIRouter(prefix="/api/v1/auth", tags=["账号"])
password_hasher = PasswordHasher.from_parameters(RFC_9106_LOW_MEMORY)
ascii_email_case = str.maketrans(ascii_uppercase, ascii_lowercase)
NewPassword = Annotated[SecretStr, Field(min_length=15, max_length=128)]


class EmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        email = value.translate(ascii_email_case)
        if len(email.encode("utf-8")) > 254:
            raise ValueError("邮箱长度超出限制")
        return email


class PatientRegistration(EmailRequest):
    password: NewPassword


class RegisteredPatient(BaseModel):
    id: UUID
    email: str
    role: Literal["patient"] = "patient"
    status: Literal["pending_email_verification"] = "pending_email_verification"


@router.post(
    "/register",
    response_model=RegisteredPatient,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"description": "该邮箱已登记"}},
    summary="注册患者账号",
)
def register_patient(
    payload: PatientRegistration, db: Annotated[Session, Depends(get_session)]
) -> RegisteredPatient:
    account = Account(
        email=payload.email,
        password_hash=password_hasher.hash(payload.password.get_secret_value()),
        role="patient",
    )
    db.add(account)
    try:
        db.flush()
        result = RegisteredPatient(id=account.id, email=account.email)
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if (
            isinstance(error.orig, UniqueViolation)
            and error.orig.diag.constraint_name == EMAIL_UNIQUE_CONSTRAINT
        ):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="该邮箱已登记") from None
        raise
    return result
