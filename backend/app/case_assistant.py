"""Answer questions about an approved public case with Nexent."""

import json
import os
from threading import BoundedSemaphore
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, StringConstraints

from app.authentication import AuthenticatedAccount, DatabaseSession
from app.case_agent_reviews import doctor_grant_at
from app.case_evidence import EvidenceInput
from app.cases import case_not_found
from app.nexent_review import LOCAL_DATA, ReviewError, capture_evidence, gdc_registration_source, load_public_scope, registration_claims, run_nexent
from app.public_case_mcp import PUBLIC_DATA, registration_path


router = APIRouter(prefix="/api/v1/cases/{case_id}/assistant", tags=["病例 AI 助手"])
ASSISTANT_AGENT = "pathology_case_assistant"
capacity = BoundedSemaphore(2)


class AssistantQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]


class AssistantAnswer(BaseModel):
    answer: str
    model: str
    evidence: list[EvidenceInput]
    registration_source: str


def assistant_model() -> tuple[int, str]:
    raw = os.getenv("PATHOLOGY_ASSISTANT_MODEL_ID", "2")
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10 or int(raw) <= 0:
        raise ReviewError("assistant_model_unavailable")
    return int(raw), os.getenv("PATHOLOGY_ASSISTANT_MODEL_LABEL", "Qwen3 4B（本地）" if raw == "2" else f"Nexent 模型 #{raw}")


@router.post("", response_model=AssistantAnswer, summary="询问公开病例资料与登记证据")
def ask_case(
    case_id: UUID, body: AssistantQuestion, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
) -> AssistantAnswer:
    grant = doctor_grant_at(db, case_id, account.id, account.role)
    if grant is None:
        raise case_not_found()
    db.rollback()
    try:
        scope = load_public_scope(case_id=case_id)
        snapshot = capture_evidence(scope)
        claims, conflict = registration_claims(scope, snapshot.inventory, snapshot.registration)
        model_id, model_name = assistant_model()
        key = os.getenv("PATHOLOGY_NEXENT_API_KEY") or (LOCAL_DATA / "nexent-runtime.key").read_text(encoding="ascii").strip()
        if not key:
            raise ReviewError("assistant_credentials_unavailable")
    except ReviewError as error:
        if str(error) == "outside_public_scope":
            raise HTTPException(409, "病例助手目前支持已开放核验的公开病例。") from None
        raise HTTPException(503, "病例助手暂时不可用。") from None
    except OSError:
        raise HTTPException(503, "病例助手暂时不可用。") from None

    context = {"question": body.question}
    if not capacity.acquire(blocking=False):
        raise HTTPException(429, "助手正在处理其他问题，请稍后再试。")
    try:
        _, intent, _ = run_nexent({
            "agent_name": ASSISTANT_AGENT,
            "model_id": model_id,
            "query": json.dumps(context, ensure_ascii=False),
            "final_answer_mode": "complete",
        }, api_key=key, timeout=110)
    except ReviewError:
        raise HTTPException(503, "模型暂时无法回答，请稍后重试。") from None
    finally:
        capacity.release()

    if doctor_grant_at(db, case_id, account.id, account.role) != grant:
        raise case_not_found()
    try:
        current_digest = capture_evidence(load_public_scope(case_id=case_id)).digest
    except ReviewError:
        current_digest = None
    if current_digest != snapshot.digest:
        raise HTTPException(409, "回答期间资料发生变化，请重新提问。")
    intent = intent.strip().lower()
    pages = "、".join(str(page) for page in claims["report_pages"])
    answers = {
        "documents": f"此病例归档了病理报告和切片预览。病理报告可从第 {pages} 页打开。",
        "relationship": f"报告与切片图像在 GDC 的登记都关联到样本 {claims['sample_code']}。报告正文与这张切片的直接对应关系仍需医生复核。",
        "registration": (
            f"组织材料登记号为 {claims['portion_code']}，切片登记号为 {claims['slide_code']}。"
            + ("两个编号的对应段存在差异，需人工核实。" if conflict else "两个编号的对应段一致。")
            + "报告正文与切片的直接对应关系仍需医生复核。"
        ),
    }
    answer = answers.get(intent, "当前资料可回答报告位置、样本关联和登记差异。现有登记无法支持这个问题。")
    evidence = [
        EvidenceInput(document_id=asset.document_id, version=asset.version, locator=locator)
        for asset in scope.assets
        for locator in ([{"kind": "pdf_page", "page": p} for p in claims["report_pages"]]
                        if asset.role == "pathology_report" else [{"kind": "file"}])
    ]
    response.headers["Cache-Control"] = "private, no-store"
    return AssistantAnswer(
        answer=answer, model=model_name, evidence=evidence if intent in answers else [],
        registration_source=gdc_registration_source(
            snapshot.registration["case_id"], expanded=registration_path(scope).parent != PUBLIC_DATA,
        ),
    )
