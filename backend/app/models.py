from datetime import date, datetime
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, String, UniqueConstraint, Uuid, func, text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB

from app.db import Base

EMAIL_UNIQUE_CONSTRAINT = "uq_accounts_email"


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        UniqueConstraint("email", name=EMAIL_UNIQUE_CONSTRAINT),
        CheckConstraint("role IN ('patient', 'doctor', 'admin')", name="ck_accounts_role"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmailVerificationCode(Base):
    __tablename__ = "email_verification_codes"

    account_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    code_digest: Mapped[str] = mapped_column(String(64))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts_remaining: Mapped[int]
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sends_in_window: Mapped[int]


class PasswordReset(Base):
    __tablename__ = "password_resets"

    account_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    token_digest: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sends_in_window: Mapped[int]


class LoginAttemptWindow(Base):
    __tablename__ = "login_attempt_windows"

    key_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    attempt_count: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class SecurityEvent(Base):
    __tablename__ = "security_events"
    __table_args__ = (
        Index("ix_security_events_time", "occurred_at", "id"),
        Index("ix_security_events_account_time", "account_id", "occurred_at", "id"),
        Index("ix_security_events_type_time", "event_type", "occurred_at", "id"),
        UniqueConstraint("dedup_key", name="uq_security_events_dedup_key"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    event_type: Mapped[str] = mapped_column(String(32))
    account_id: Mapped[UUID | None] = mapped_column(Uuid)
    session_id: Mapped[UUID | None] = mapped_column(Uuid)
    source_ip: Mapped[str | None] = mapped_column(String(45))
    limit_scope: Mapped[str | None] = mapped_column(String(8))
    dedup_key: Mapped[str | None] = mapped_column(String(64))


class AccountSession(Base):
    __tablename__ = "account_sessions"
    __table_args__ = (
        Index("ix_account_sessions_account_expiry", "account_id", "expires_at"),
        UniqueConstraint("token_digest", name="uq_account_sessions_token_digest"),
        CheckConstraint("role_at_login IN ('patient', 'doctor', 'admin')", name="ck_sessions_role_at_login"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, server_default=func.gen_random_uuid())
    token_digest: Mapped[str] = mapped_column(String(64))
    account_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    absolute_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revocation_reason: Mapped[str | None] = mapped_column(String(20))
    dpop_thumbprint: Mapped[str | None] = mapped_column(String(43))
    role_at_login: Mapped[str | None] = mapped_column(String(16))
    user_agent: Mapped[str | None] = mapped_column(String(512))


class RefreshToken(Base):
    __tablename__ = "account_refresh_tokens"
    __table_args__ = (
        Index(
            "uq_account_refresh_tokens_active_session", "session_id",
            unique=True, postgresql_where=text("used_at IS NULL"),
        ),
    )

    token_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[UUID] = mapped_column(
        ForeignKey("account_sessions.id", ondelete="CASCADE"), index=True
    )
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DPoPProof(Base):
    __tablename__ = "dpop_proofs"

    proof_digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class DoctorApplication(Base):
    __tablename__ = "doctor_applications"
    __table_args__ = (
        CheckConstraint(
            "(status = 'pending' AND reviewed_at IS NULL AND reviewed_by IS NULL AND review_note IS NULL) "
            "OR (status = 'approved' AND reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL) "
            "OR (status = 'rejected' AND reviewed_at IS NOT NULL AND reviewed_by IS NOT NULL "
            "AND review_note IS NOT NULL AND length(trim(review_note)) > 0)",
            name="ck_doctor_applications_review",
        ),
        Index(
            "uq_doctor_applications_pending_account", "account_id",
            unique=True, postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_doctor_applications_account_created", "account_id", "created_at"),
        Index("ix_doctor_applications_status_created", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    account_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    full_name: Mapped[str] = mapped_column(String(80))
    hospital: Mapped[str] = mapped_column(String(160))
    department: Mapped[str] = mapped_column(String(80))
    license_number: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[UUID | None] = mapped_column(ForeignKey("accounts.id"))
    review_note: Mapped[str | None] = mapped_column(String(500))


class CaseRecord(Base):
    __tablename__ = "cases"
    __table_args__ = (Index("ix_cases_patient_created", "patient_id", "created_at", "id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    patient_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    review_reason: Mapped[str] = mapped_column(String(1000))
    original_hospital: Mapped[str] = mapped_column(String(160))
    visit_date: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class CaseDoctorGrant(Base):
    __tablename__ = "case_doctor_grants"
    __table_args__ = (
        Index(
            "ix_case_doctor_grants_active_doctor", "doctor_id", "case_id",
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True)
    doctor_id: Mapped[UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CaseDocument(Base):
    __tablename__ = "case_documents"
    __table_args__ = (Index("ix_case_documents_case_created", "case_id", "created_at", "id"),)

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    document_type: Mapped[str] = mapped_column(String(32))
    source_hospital: Mapped[str] = mapped_column(String(160))
    examination_date: Mapped[date | None] = mapped_column(Date)
    sample_number: Mapped[str | None] = mapped_column(String(80))
    latest_version: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class CaseDocumentVersion(Base):
    __tablename__ = "case_document_versions"
    __table_args__ = (
        UniqueConstraint("document_id", "version", name="uq_case_document_versions_number"),
        CheckConstraint("version > 0 AND size_bytes > 0", name="ck_case_document_versions_positive"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("case_documents.id", ondelete="CASCADE"))
    version: Mapped[int]
    filename: Mapped[str] = mapped_column(String(200))
    media_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class DocumentExtraction(Base):
    __tablename__ = "document_extractions"

    version_id: Mapped[UUID] = mapped_column(
        ForeignKey("case_document_versions.id", ondelete="CASCADE"), primary_key=True,
    )
    result: Mapped[dict] = mapped_column(JSONB)
    analyzed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class CaseOntologyRelease(Base):
    __tablename__ = "case_ontology_releases"

    revision: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    mapping_version: Mapped[str] = mapped_column(String(80), unique=True)
    aliases: Mapped[dict] = mapped_column(JSONB)
    method_metadata: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    summary: Mapped[str] = mapped_column(String(1000))
    published_by: Mapped[UUID | None] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class CaseSample(Base):
    __tablename__ = "case_samples"
    __table_args__ = (
        UniqueConstraint(
            "case_id", "source_hospital", "sample_number", "collection_date", name="uq_case_samples_identity",
        ),
        Index(
            "uq_case_samples_without_date", "case_id", "source_hospital", "sample_number",
            unique=True, postgresql_where=text("collection_date IS NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    source_hospital: Mapped[str] = mapped_column(String(160))
    sample_number: Mapped[str] = mapped_column(String(80))
    collection_date: Mapped[date | None] = mapped_column(Date)


class SampleEvidenceLink(Base):
    __tablename__ = "sample_evidence_links"
    __table_args__ = (
        UniqueConstraint("sample_id", "version_id", "locator", name="uq_sample_evidence_location"),
        Index("ix_sample_evidence_links_version", "version_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    sample_id: Mapped[UUID] = mapped_column(ForeignKey("case_samples.id", ondelete="CASCADE"))
    version_id: Mapped[UUID] = mapped_column(ForeignKey("case_document_versions.id", ondelete="CASCADE"))
    locator: Mapped[dict] = mapped_column(JSONB)


class CaseIssue(Base):
    __tablename__ = "case_issues"
    __table_args__ = (
        Index("ix_case_issues_case_opened", "case_id", "opened_at", "id"),
        CheckConstraint(
            "submission_count >= 0 AND "
            "((closed_at IS NULL AND closed_by IS NULL AND close_note IS NULL) OR "
            "(closed_at IS NOT NULL AND closed_by IS NOT NULL AND submission_count > 0))",
            name="ck_case_issues_closure",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    description: Mapped[str] = mapped_column(String(1000))
    opened_by: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    submission_count: Mapped[int]
    closed_by: Mapped[UUID | None] = mapped_column(ForeignKey("accounts.id"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    close_note: Mapped[str | None] = mapped_column(String(1000))
    graph_context: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))

    @property
    def status(self) -> str:
        if self.closed_at is not None:
            return "closed"
        if self.submission_count:
            return "awaiting_confirmation"
        return "awaiting_submission"


class CaseIssueSubmission(Base):
    __tablename__ = "case_issue_submissions"
    __table_args__ = (Index("ix_case_issue_submissions_issue", "issue_id"),)

    version_id: Mapped[UUID] = mapped_column(
        ForeignKey("case_document_versions.id", ondelete="CASCADE"), primary_key=True,
    )
    issue_id: Mapped[UUID] = mapped_column(ForeignKey("case_issues.id", ondelete="CASCADE"))
    submitted_by: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"))


class CaseReview(Base):
    __tablename__ = "case_reviews"
    __table_args__ = (
        CheckConstraint("(started_at IS NULL) = (started_by IS NULL)", name="ck_case_reviews_start"),
        CheckConstraint(
            "(completed_at IS NULL AND completed_by IS NULL AND note IS NULL) OR "
            "(started_at IS NOT NULL AND completed_at IS NOT NULL AND completed_by IS NOT NULL AND note IS NOT NULL)",
            name="ck_case_reviews_completion",
        ),
    )

    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True)
    submitted_by: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"))
    submitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    started_by: Mapped[UUID | None] = mapped_column(ForeignKey("accounts.id"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_by: Mapped[UUID | None] = mapped_column(ForeignKey("accounts.id"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(String(2000))


class CaseReviewEvidence(Base):
    __tablename__ = "case_review_evidence"
    __table_args__ = (Index("ix_case_review_evidence_version", "version_id"),)

    case_id: Mapped[UUID] = mapped_column(ForeignKey("case_reviews.case_id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[UUID] = mapped_column(ForeignKey("case_document_versions.id"))
    locator: Mapped[dict] = mapped_column(JSONB)


class CaseHandoff(Base):
    __tablename__ = "case_handoffs"
    __table_args__ = (CheckConstraint("version > 0", name="ck_case_handoffs_version"),)

    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(primary_key=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    snapshot: Mapped[dict] = mapped_column(JSONB)


class CaseAuditEvent(Base):
    __tablename__ = "case_audit_events"
    __table_args__ = (
        Index("ix_case_audit_time", "occurred_at", "id"),
        Index("ix_case_audit_case_time", "case_id", "occurred_at", "id"),
        Index("ix_case_audit_actor_time", "actor_id", "occurred_at", "id"),
        CheckConstraint("actor_role IN ('patient', 'doctor')", name="ck_case_audit_role"),
        CheckConstraint(
            "(event_type IN ('document_preview_requested', 'document_download_requested', "
            "'document_text_read', 'document_rows_read') "
            "AND document_id IS NOT NULL AND version IS NOT NULL AND version > 0 AND doctor_id IS NULL) OR "
            "(event_type IN ('doctor_access_granted', 'doctor_access_revoked') "
            "AND document_id IS NULL AND version IS NULL AND doctor_id IS NOT NULL AND actor_role = 'patient')",
            name="ck_case_audit_target",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    event_type: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[UUID] = mapped_column(Uuid)
    actor_role: Mapped[str] = mapped_column(String(16))
    case_id: Mapped[UUID] = mapped_column(Uuid)
    document_id: Mapped[UUID | None] = mapped_column(Uuid)
    version: Mapped[int | None]
    doctor_id: Mapped[UUID | None] = mapped_column(Uuid)


class CaseAgentReviewJob(Base):
    __tablename__ = "case_agent_review_jobs"
    __table_args__ = (
        UniqueConstraint("case_id", "requested_by", "grant_at", "request_key", name="uq_case_agent_review_request"),
        Index("ix_case_agent_review_history", "case_id", "requested_by", "grant_at", "created_at", "id"),
        Index("ix_case_agent_review_queue", "created_at", "id", postgresql_where=text("status = 'queued'")),
        Index("uq_case_agent_review_active", "case_id", "requested_by", "grant_at", unique=True,
              postgresql_where=text("status IN ('queued', 'running')")),
        CheckConstraint(
            "(status = 'queued' AND started_at IS NULL AND finished_at IS NULL AND result IS NULL AND error_code IS NULL) OR "
            "(status = 'running' AND started_at IS NOT NULL AND finished_at IS NULL AND result IS NULL AND error_code IS NULL) OR "
            "(status = 'completed' AND started_at IS NOT NULL AND finished_at IS NOT NULL AND result IS NOT NULL AND error_code IS NULL) OR "
            "(status = 'failed' AND started_at IS NOT NULL AND finished_at IS NOT NULL AND result IS NULL AND error_code IS NOT NULL)",
            name="ck_case_agent_review_state",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    case_id: Mapped[UUID] = mapped_column(ForeignKey("cases.id", ondelete="CASCADE"))
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("accounts.id"))
    grant_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    request_key: Mapped[UUID] = mapped_column(Uuid)
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    error_code: Mapped[str | None] = mapped_column(String(90))
