"""Publish immutable, reviewed versions of the case graph's handover vocabulary."""

import hashlib
import json
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.authentication import Administrator, DatabaseSession, LockedSessionAccount
from app.models import CaseOntologyRelease
from pathology_kg.handover import CURRENT_PROFILE, HEADERS, LEGACY_PROFILE, ReviewedMapping, load_reviewed_mapping
from pathology_kg.model import header_key
from pathology_kg.ontology_builder import ALGORITHM_VERSION, method_descriptor
from pathology_kg.standards import FHIR_VERSION, STANDARD_ALIGNMENT_VERSION, standard_reference


router = APIRouter(prefix="/api/v1/admin/case-ontology/releases", tags=["病例图谱本体"])
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500,
                                             pattern=r"^[^\x00]+$")]
MappingVersion = Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._/-]+$")]
HandoverField = Literal["origin_org", "origin_accession", "origin_block", "receiving_org",
                       "receiving_accession", "receiving_slide", "transfer_ref"]


class AliasReview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    header: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80,
                                             pattern=r"^[^\x00\r\n]+$")]
    field: HandoverField
    reference: ShortText

    @field_validator("header")
    @classmethod
    def normalize_header(cls, value: str) -> str:
        value = header_key(value)
        if not value or len(value) > 80 or value in HEADERS:
            raise ValueError("不能重定义内置表头")
        return value


class PublishOntology(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version: MappingVersion
    summary: ShortText
    aliases: Annotated[list[AliasReview], Field(max_length=40)] = Field(default_factory=list)
    remove_headers: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=80)]],
                              Field(max_length=40)] = Field(default_factory=list)


def latest_release(db: Session) -> CaseOntologyRelease | None:
    return db.scalar(select(CaseOntologyRelease).order_by(CaseOntologyRelease.revision.desc()).limit(1))


def release_mapping(record: CaseOntologyRelease) -> ReviewedMapping:
    return ReviewedMapping(record.mapping_version, record.aliases)


def current_mapping(db: Session) -> ReviewedMapping:
    record = latest_release(db)
    if record is not None:
        return release_mapping(record)
    return deployment_mapping()


def deployment_mapping() -> ReviewedMapping:
    try:
        return load_reviewed_mapping()
    except (OSError, ValueError):
        raise HTTPException(503, "病例图谱映射配置不可用") from None


def previous_mapping(db: Session, mapping: ReviewedMapping) -> ReviewedMapping:
    if mapping.version == LEGACY_PROFILE:
        return mapping
    if mapping.version == CURRENT_PROFILE:
        return ReviewedMapping(LEGACY_PROFILE)
    revision = select(CaseOntologyRelease.revision).where(
        CaseOntologyRelease.mapping_version == mapping.version
    ).scalar_subquery()
    record = db.scalar(select(CaseOntologyRelease).where(CaseOntologyRelease.revision < revision)
                       .order_by(CaseOntologyRelease.revision.desc()).limit(1))
    return release_mapping(record) if record else ReviewedMapping(CURRENT_PROFILE)


def mapping_by_version(db: Session, version: str) -> ReviewedMapping:
    if version in {LEGACY_PROFILE, CURRENT_PROFILE}:
        return ReviewedMapping(version)
    record = db.scalar(select(CaseOntologyRelease).where(CaseOntologyRelease.mapping_version == version))
    if record is not None:
        return release_mapping(record)
    mapping = current_mapping(db)
    if version == mapping.version:
        return mapping
    raise HTTPException(404, "图谱映射版本不存在")


@router.get("", summary="查询已发布的图谱本体版本")
def get_releases(_admin: Administrator, db: DatabaseSession, response: Response) -> dict:
    records = db.scalars(select(CaseOntologyRelease).order_by(CaseOntologyRelease.revision.desc())).all()
    response.headers["Cache-Control"] = "private, no-store"
    return {
        "active_version": records[0].mapping_version if records else current_mapping(db).version,
        "built_in_versions": [LEGACY_PROFILE, CURRENT_PROFILE],
        "candidate_method": method_descriptor(),
        "standard_alignment": {
            "system": "HL7 FHIR", "version": FHIR_VERSION,
            "alignment_version": STANDARD_ALIGNMENT_VERSION,
        },
        "releases": [release_info(record) for record in records],
    }


@router.post("", status_code=201, summary="审核并发布交接表本体映射")
def publish_release(payload: PublishOntology, admin: LockedSessionAccount, db: DatabaseSession,
                    response: Response) -> dict:
    if admin.role != "admin":
        raise HTTPException(403, "需要管理员权限")
    headers = {item.header for item in payload.aliases}
    removals = {header_key(value) for value in payload.remove_headers}
    if len(headers) != len(payload.aliases) or len(removals) != len(payload.remove_headers) or headers & removals:
        raise HTTPException(422, "同一表头只能审核一次")
    # Version allocation and comparison stay in one transaction across workers.
    db.execute(text("LOCK TABLE case_ontology_releases IN SHARE ROW EXCLUSIVE MODE"))
    previous = latest_release(db)
    active = release_mapping(previous) if previous else deployment_mapping()
    if payload.base_version != active.version:
        raise HTTPException(409, "图谱版本已经更新，请基于当前版本重新审核")

    aliases = dict(active.aliases)
    if not removals <= aliases.keys():
        raise HTTPException(422, "只能撤下已发布的扩展表头")
    for header in removals:
        del aliases[header]
    for item in payload.aliases:
        existing = aliases.get(item.header)
        if existing is not None and (existing["field"], existing["reference"]) == (item.field, item.reference):
            continue
        aliases[item.header] = {"field": item.field, "reference": item.reference, "reviewed_by": str(admin.id),
                                "standard": standard_reference("fields", item.field)}
    if aliases == active.aliases:
        raise HTTPException(422, "本次审核没有可发布的变更")
    if len(aliases) > 200:
        raise HTTPException(422, "已审核表头超过 200 项")
    if previous is None and active.version != CURRENT_PROFILE:
        db.add(CaseOntologyRelease(revision=0, mapping_version=active.version, aliases=active.aliases,
                                   summary="归档原部署的审核映射", published_by=None))
    revision = previous.revision + 1 if previous else 1
    version = f"case-ontology/{revision}"
    if version == active.version or db.scalar(
        select(CaseOntologyRelease.revision).where(CaseOntologyRelease.mapping_version == version)
    ) is not None:
        revision += 1
        version = f"case-ontology/{revision}"
    record = CaseOntologyRelease(
        revision=revision,
        mapping_version=version,
        aliases=aliases,
        method_metadata={
            "candidate_algorithm": ALGORITHM_VERSION,
            "standard_system": "HL7 FHIR",
            "standard_version": FHIR_VERSION,
            "standard_alignment_version": STANDARD_ALIGNMENT_VERSION,
            "publication_policy": "administrator_review_required",
        },
        summary=payload.summary,
        published_by=admin.id,
    )
    db.add(record)
    db.flush()
    result = release_info(record)
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result


def release_info(record: CaseOntologyRelease) -> dict:
    metadata = record.method_metadata or {"publication_policy": "legacy_release"}
    metadata_sha256 = hashlib.sha256(
        json.dumps(metadata, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {
        "revision": record.revision, "mapping_version": record.mapping_version, "aliases": record.aliases,
        "summary": record.summary, "published_by": record.published_by, "published_at": record.published_at,
        "sha256": release_mapping(record).fingerprint,
        "method_metadata": metadata,
        "method_metadata_sha256": metadata_sha256,
    }
