"""Doctor endpoints for asynchronous Nexent case reviews."""

import json
import os
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, computed_field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.authentication import AuthenticatedAccount, DatabaseSession, LockedSessionAccount
from app.cases import UtcDatetime, accessible_cases, case_not_found, lock_doctor_case
from app.models import CaseAgentReviewJob, CaseDoctorGrant, CaseRecord
from app.nexent_review import (
    LOCAL_DATA, ReviewCandidate, ReviewError, capture_evidence, gdc_registration_source, load_public_scope,
    registration_claims, run_nexent,
)
from app.public_case_mcp import PublicAsset, registration_path


router = APIRouter(prefix="/api/v1/cases/{case_id}/agent-reviews", tags=["Nexent 病例核验"])
draft_capacity = BoundedSemaphore()


class ReviewRecommendation(BaseModel):
    priority: Literal["high", "routine"]
    title: str
    rationale: str
    supplement_draft: str


class AgentReviewResult(BaseModel):
    agent: str
    conversation_id: int | None
    tools_called: list[str]
    agent_status: Literal["evidence_checked", "unverified"]
    agent_error: str | None
    model_override_id: int | None
    status: Literal["needs_human_review"]
    reason: str
    report_body_to_slide: Literal["unconfirmed"]
    claims: ReviewCandidate
    document_evidence: list[PublicAsset]
    registration_source: str
    registration_snapshot_sha256: str
    evidence_snapshot_sha256: str

    @computed_field
    @property
    def recommendation(self) -> ReviewRecommendation:
        if self.reason == "gdc_portion_slide_barcode_conflict":
            return ReviewRecommendation(
                priority="high",
                title="优先核对样本登记",
                rationale=(
                    f"GDC 登记的组织材料号 {self.claims.portion_code} 与切片号 "
                    f"{self.claims.slide_code} 的对应段有差异。请先核对切片标签和送检登记。"
                ),
                supplement_draft=(
                    "请补交能核对该切片来源的清晰标签照片，以及对应的送检单或切片交接清单。"
                    f"请标明样本号 {self.claims.sample_code}，以便核对组织材料号与切片号的对应关系。"
                ),
            )
        return ReviewRecommendation(
            priority="routine",
            title="常规核对报告与切片",
            rationale="组织材料与切片登记号的对应段一致。请继续核对报告正文是否对应这张切片。",
            supplement_draft=(
                "如现有资料不能确认对应关系，请补交带完整样本编号的送检单或切片交接清单，"
                f"以核对样本 {self.claims.sample_code} 的病理报告和切片。"
            ),
        )


class AgentReviewJobInfo(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    case_id: UUID
    requested_by: UUID
    evidence_sha256: str
    status: Literal["queued", "running", "completed", "failed"]
    created_at: UtcDatetime
    started_at: UtcDatetime | None
    finished_at: UtcDatetime | None
    result: AgentReviewResult | None
    error_code: str | None


class AgentReviewAvailability(BaseModel):
    available: bool


class PublicCaseEvidence(BaseModel):
    claims: ReviewCandidate
    document_evidence: list[PublicAsset]
    registration_source: str
    registration_snapshot_sha256: str
    barcode_status: Literal["consistent", "conflict"]


class HandoffDraft(BaseModel):
    text: str


def doctor_grant_at(db: Session, case_id: UUID, account_id: UUID, role: str):
    if role != "doctor":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "需要医生账号")
    return db.scalar(
        accessible_cases(account_id, role).where(CaseRecord.id == case_id)
        .with_only_columns(CaseDoctorGrant.granted_at, maintain_column_froms=True)
    )


def current_jobs(db: Session, case_id: UUID, account_id: UUID, role: str):
    grant_at = doctor_grant_at(db, case_id, account_id, role)
    if grant_at is None:
        raise case_not_found()
    return select(CaseAgentReviewJob).where(
        CaseAgentReviewJob.case_id == case_id,
        CaseAgentReviewJob.requested_by == account_id,
        CaseAgentReviewJob.grant_at == grant_at,
    ), grant_at


@router.post("", response_model=AgentReviewJobInfo, status_code=202, summary="发起公开病例 AI 核验")
def create_job(
    case_id: UUID, account: LockedSessionAccount, db: DatabaseSession, response: Response,
    request_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> AgentReviewJobInfo:
    lock_doctor_case(db, case_id, account.id, account.role)
    jobs, grant_at = current_jobs(db, case_id, account.id, account.role)
    job = db.scalar(jobs.where(CaseAgentReviewJob.request_key == request_key))
    if job is not None:
        response.status_code = status.HTTP_200_OK
    else:
        try:
            scope = load_public_scope(case_id=case_id)
            snapshot = capture_evidence(scope)
            registration_claims(scope, snapshot.inventory, snapshot.registration)
        except ReviewError as exc:
            error = status.HTTP_409_CONFLICT if str(exc) == "outside_public_scope" else status.HTTP_503_SERVICE_UNAVAILABLE
            raise HTTPException(error, {"code": str(exc)}) from None
        active_id = db.scalar(
            jobs.with_only_columns(CaseAgentReviewJob.id).where(CaseAgentReviewJob.status.in_(("queued", "running")))
        )
        if active_id is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, {"code": "agent_review_active", "job_id": str(active_id)})
        job = CaseAgentReviewJob(
            case_id=case_id, requested_by=account.id, grant_at=grant_at, request_key=request_key,
            evidence_sha256=snapshot.digest, status="queued",
        )
        db.add(job)
        db.flush()
    info = AgentReviewJobInfo.model_validate(job)
    db.commit()
    response.headers["Location"] = f"/api/v1/cases/{case_id}/agent-reviews/{info.id}"
    response.headers["Cache-Control"] = "private, no-store"
    return info


@router.get("", response_model=list[AgentReviewJobInfo], summary="查看当前病例的 AI 核验任务")
def list_jobs(
    case_id: UUID, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
    offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[CaseAgentReviewJob]:
    jobs, _ = current_jobs(db, case_id, account.id, account.role)
    response.headers["Cache-Control"] = "private, no-store"
    return list(db.scalars(jobs.order_by(CaseAgentReviewJob.created_at.desc(), CaseAgentReviewJob.id.desc())
                           .offset(offset).limit(limit)))


@router.get("/availability", response_model=AgentReviewAvailability, summary="查看病例是否开放 AI 核验")
def review_availability(
    case_id: UUID, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
) -> AgentReviewAvailability:
    if doctor_grant_at(db, case_id, account.id, account.role) is None:
        raise case_not_found()
    response.headers["Cache-Control"] = "private, no-store"
    try:
        load_public_scope(case_id=case_id)
        return AgentReviewAvailability(available=True)
    except ReviewError:
        return AgentReviewAvailability(available=False)


@router.get("/public-evidence", response_model=PublicCaseEvidence, summary="查看病例公开原件及 GDC 登记关系")
def public_case_evidence(
    case_id: UUID, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
) -> PublicCaseEvidence:
    lock_doctor_case(db, case_id, account.id, account.role)
    try:
        scope = load_public_scope(case_id=case_id)
        snapshot = capture_evidence(scope)
        claims, has_conflict = registration_claims(scope, snapshot.inventory, snapshot.registration)
        registration_url = gdc_registration_source(
            snapshot.registration["case_id"], expanded=registration_path(scope).parent != LOCAL_DATA,
        )
    except ReviewError as exc:
        if str(exc) == "outside_public_scope":
            raise HTTPException(404, "该病例未归档公开登记证据", headers={"Cache-Control": "private, no-store"}) from None
        raise HTTPException(503, "暂时无法核对公开登记证据", headers={"Cache-Control": "private, no-store"}) from None
    except (KeyError, TypeError, ValueError):
        raise HTTPException(503, "公开登记数据不完整", headers={"Cache-Control": "private, no-store"}) from None
    response.headers["Cache-Control"] = "private, no-store"
    return PublicCaseEvidence(
        claims=ReviewCandidate.model_validate(claims), document_evidence=scope.assets,
        registration_source=registration_url, registration_snapshot_sha256=snapshot.registration_sha256,
        barcode_status="conflict" if has_conflict else "consistent",
    )


@router.get("/{job_id}", response_model=AgentReviewJobInfo, summary="查看 AI 核验进度与证据")
def get_job(
    case_id: UUID, job_id: UUID, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
) -> AgentReviewJobInfo:
    jobs, _ = current_jobs(db, case_id, account.id, account.role)
    job = db.scalar(jobs.where(CaseAgentReviewJob.id == job_id))
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "核验任务不存在", headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "private, no-store"
    return AgentReviewJobInfo.model_validate(job)


@router.post("/{job_id}/handoff-draft", response_model=HandoffDraft, summary="从已核对的公开证据生成交接草稿")
def draft_handoff(
    case_id: UUID, job_id: UUID, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
) -> HandoffDraft:
    jobs, grant_at = current_jobs(db, case_id, account.id, account.role)
    job = db.scalar(jobs.where(CaseAgentReviewJob.id == job_id))
    if job is None:
        raise HTTPException(404, "核验任务不存在")
    if job.status != "completed" or job.result is None:
        raise HTTPException(409, "请先完成公开病例核验")
    result = AgentReviewResult.model_validate(job.result)
    db.rollback()

    if not draft_capacity.acquire(blocking=False):
        raise HTTPException(429, "正在生成另一份交接草稿，请稍后再试")
    try:
        scope = load_public_scope(case_id=case_id)
        if capture_evidence(scope).digest != result.evidence_snapshot_sha256:
            raise HTTPException(409, "证据已变化，请重新发起核验")
        key = os.getenv("PATHOLOGY_NEXENT_API_KEY") or (LOCAL_DATA / "nexent-runtime.key").read_text(encoding="ascii").strip()
        if not key:
            raise ReviewError("nexent_credential_unavailable")
        payload = {
            "claims": result.claims.model_dump(),
            "number_segments_differ": result.recommendation.priority == "high",
            "registration_url": result.registration_source,
            "supplement_suggestion": result.recommendation.supplement_draft,
        }
        _, answer, _ = run_nexent({
            "agent_name": "pathology_public_handoff",
            "query": json.dumps(payload, ensure_ascii=False),
            "final_answer_mode": "complete",
        }, api_key=key, timeout=55)
        answer = answer.strip()
        if not all(part in answer for part in (
            "已有资料", "待核对关系", "建议补交", result.claims.portion_code, result.claims.slide_code,
        )):
            raise ReviewError("handoff_draft_incomplete")
        if doctor_grant_at(db, case_id, account.id, account.role) != grant_at:
            raise case_not_found()
        if capture_evidence(scope).digest != result.evidence_snapshot_sha256:
            raise HTTPException(409, "草稿生成期间证据发生变化，请重新发起核验")
    except (OSError, ReviewError):
        raise HTTPException(503, "交接草稿生成暂不可用，请稍后重试") from None
    finally:
        draft_capacity.release()
    response.headers["Cache-Control"] = "private, no-store"
    return HandoffDraft(text=answer)
