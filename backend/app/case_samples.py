from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import Select, exists, func, literal, select, union_all
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.authentication import AccountInfo, AuthenticatedAccount, DatabaseSession, LockedSessionAccount
from app.case_documents import accessible_documents, document_not_found, readable_version
from app.case_evidence import EvidenceInput, validate_locator
from app.cases import Limit, Offset, accessible_cases, case_not_found, non_null_text, owned_case, require_patient
from app.models import CaseDocument, CaseDocumentVersion, CaseRecord, CaseSample, SampleEvidenceLink

router = APIRouter(prefix="/api/v1/cases/{case_id}", tags=["样本与证据"])


class SampleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_hospital: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160, pattern=non_null_text)
    ]
    sample_number: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=non_null_text)
    ]
    collection_date: date | None = None


class SampleInfo(SampleInput):
    model_config = ConfigDict(from_attributes=True)
    id: UUID


class EvidenceInfo(EvidenceInput):
    link_id: UUID | None
    method: Literal["manual", "metadata_match"]
    filename: str
    document_type: str


class SampleMatches(BaseModel):
    status: Literal["matched", "needs_confirmation"]
    candidate_count: int
    candidates: list[SampleInfo]


def require_access(db: Session, case_id: UUID, account: AccountInfo) -> Select[tuple[CaseRecord]]:
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
    if db.scalar(allowed.with_only_columns(CaseRecord.id)) is None:
        raise case_not_found()
    return allowed


def sample_not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "样本不存在", headers={"Cache-Control": "no-store"})


@router.post("/samples", response_model=SampleInfo, status_code=201, summary="登记病例样本")
def create_sample(
    case_id: UUID, payload: SampleInput, account: LockedSessionAccount, db: DatabaseSession,
) -> SampleInfo:
    require_patient(account.role)
    owned_case(db, case_id, account.id, lock=True)
    identity = (
        CaseSample.case_id == case_id,
        CaseSample.source_hospital == payload.source_hospital,
        CaseSample.sample_number == payload.sample_number,
        CaseSample.collection_date == payload.collection_date,
    )
    if db.scalar(select(CaseSample.id).where(*identity)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "样本档案已存在")
    sample = CaseSample(case_id=case_id, **payload.model_dump())
    db.add(sample)
    db.flush()
    result = SampleInfo.model_validate(sample)
    db.commit()
    return result


@router.get("/samples", response_model=list[SampleInfo], summary="查看病例样本")
def list_samples(
    case_id: UUID, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> list[SampleInfo]:
    allowed = require_access(db, case_id, account)
    samples = db.scalars(
        select(CaseSample)
        .where(CaseSample.case_id == case_id, allowed.exists())
        .order_by(CaseSample.source_hospital, CaseSample.sample_number, CaseSample.id)
        .offset(offset)
        .limit(limit)
    )
    return [SampleInfo.model_validate(sample) for sample in samples]


@router.get(
    "/documents/{document_id}/sample-matches", response_model=SampleMatches, summary="查询资料的候选样本",
)
def document_sample_matches(
    case_id: UUID, document_id: UUID, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> SampleMatches:
    document_query = accessible_documents(case_id, account).where(CaseDocument.id == document_id)
    document = db.scalar(document_query)
    if document is None:
        raise document_not_found()
    candidates = select(CaseSample).where(
        CaseSample.case_id == case_id,
        CaseSample.source_hospital == document.source_hospital,
        CaseSample.sample_number == document.sample_number,
        document_query.exists(),
    )
    count = db.scalar(candidates.with_only_columns(func.count(CaseSample.id))) or 0
    samples = db.scalars(candidates.order_by(CaseSample.id).offset(offset).limit(limit))
    return SampleMatches(
        status="matched" if count == 1 else "needs_confirmation",
        candidate_count=count, candidates=[SampleInfo.model_validate(sample) for sample in samples],
    )


@router.post("/samples/{sample_id}/evidence", response_model=EvidenceInfo, summary="手动关联原件版本和位置")
def add_sample_evidence(
    case_id: UUID, sample_id: UUID, payload: EvidenceInput, account: LockedSessionAccount, db: DatabaseSession,
) -> EvidenceInfo:
    require_patient(account.role)
    owned_case(db, case_id, account.id, lock=True)
    if db.scalar(select(CaseSample.id).where(CaseSample.id == sample_id, CaseSample.case_id == case_id)) is None:
        raise sample_not_found()
    identity = AccountInfo.model_validate(account, from_attributes=True)
    record, path = readable_version(db, case_id, payload.document_id, payload.version, identity)
    locator = payload.locator
    validate_locator(locator, record.media_type, path)

    location = locator.model_dump(exclude_none=True)
    link = db.scalar(select(SampleEvidenceLink).where(
        SampleEvidenceLink.sample_id == sample_id,
        SampleEvidenceLink.version_id == record.id,
        SampleEvidenceLink.locator == location,
    ))
    if link is None:
        link = SampleEvidenceLink(sample_id=sample_id, version_id=record.id, locator=location)
        db.add(link)
        db.flush()
    doc = db.get(CaseDocument, record.document_id)
    result = EvidenceInfo(
        **payload.model_dump(), link_id=link.id, method="manual",
        filename=record.filename, document_type=doc.document_type,
    )
    db.commit()
    return result


@router.delete("/samples/{sample_id}/evidence/{link_id}", status_code=204, summary="移除手动关联")
def remove_sample_evidence(
    case_id: UUID, sample_id: UUID, link_id: UUID, account: LockedSessionAccount, db: DatabaseSession,
) -> Response:
    require_patient(account.role)
    owned_case(db, case_id, account.id, lock=True)
    link = db.scalar(
        select(SampleEvidenceLink).join(CaseSample, CaseSample.id == SampleEvidenceLink.sample_id).where(
            CaseSample.case_id == case_id, CaseSample.id == sample_id, SampleEvidenceLink.id == link_id,
        )
    )
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "证据关联不存在")
    db.delete(link)
    db.commit()
    return Response(status_code=204, headers={"Cache-Control": "no-store"})


@router.get("/samples/{sample_id}/evidence", response_model=list[EvidenceInfo], summary="查看样本的关联资料和来源位置")
def list_sample_evidence(
    case_id: UUID, sample_id: UUID, account: AuthenticatedAccount, db: DatabaseSession,
    offset: Offset = 0, limit: Limit = 20,
) -> list[EvidenceInfo]:
    allowed = require_access(db, case_id, account)
    sample = db.scalar(
        select(CaseSample).where(CaseSample.id == sample_id, CaseSample.case_id == case_id, allowed.exists())
    )
    if sample is None:
        raise sample_not_found()
    columns = (
        CaseDocument.id.label("document_id"), CaseDocumentVersion.version, CaseDocumentVersion.filename,
        CaseDocument.document_type,
    )
    evidence = select(*columns).join(
        CaseDocumentVersion, CaseDocumentVersion.document_id == CaseDocument.id,
    ).where(CaseDocument.case_id == case_id, allowed.exists())
    manual = evidence.join(SampleEvidenceLink, SampleEvidenceLink.version_id == CaseDocumentVersion.id).where(
        SampleEvidenceLink.sample_id == sample.id,
    ).add_columns(
        SampleEvidenceLink.id.label("link_id"), literal("manual").label("method"), SampleEvidenceLink.locator,
    )
    unambiguous = ~exists().where(
        CaseSample.case_id == case_id, CaseSample.source_hospital == sample.source_hospital,
        CaseSample.sample_number == sample.sample_number, CaseSample.id != sample.id,
    )
    already_linked = exists().where(
        SampleEvidenceLink.version_id == CaseDocumentVersion.id, SampleEvidenceLink.sample_id == sample.id,
    )
    matched = evidence.where(
        CaseDocument.source_hospital == sample.source_hospital, CaseDocument.sample_number == sample.sample_number,
        CaseDocumentVersion.version == CaseDocument.latest_version, unambiguous, ~already_linked,
    ).add_columns(
        literal(None).label("link_id"), literal("metadata_match").label("method"),
        literal({"kind": "file"}, type_=JSONB).label("locator"),
    )
    combined = union_all(manual, matched).subquery()
    records = db.execute(
        select(combined).order_by(combined.c.document_id, combined.c.version.desc(), combined.c.link_id)
        .offset(offset).limit(limit)
    ).mappings()
    return [EvidenceInfo.model_validate(record) for record in records]
