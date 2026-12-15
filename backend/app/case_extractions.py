import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select, tuple_
from sqlalchemy.dialects.postgresql import insert

from app.authentication import (
    AuthenticatedAccount, AuthenticatedSession, DatabaseSession, LockedSessionAccount, SessionCredential,
    lock_session_account,
)
from app.case_documents import VersionNumber, document_not_found, readable_version
from app.case_issues import IssueCloseInput, IssueInfo, close_loaded_issue, issues_for_case, require_issue, save_issue
from app.case_ontology import MappingVersion, current_mapping, mapping_by_version, previous_mapping
from app.cases import UtcDatetime, accessible_cases, case_not_found, lock_doctor_case, require_patient
from app.graph_supplement import confirmed_cross_hospital_paths, cross_hospital_action, graph_supplement
from app.models import CaseDocument, CaseDocumentVersion, CaseIssue, CaseIssueSubmission, CaseRecord, DocumentExtraction
from app.document_review_advice import document_review_advice
from app.case_agent_reviews import doctor_grant_at
from app.document_review_mcp import COMPARE_TOOL, DECISION_TOOL, GRAPH_TOOL, TOOL, publish_evidence, ticket_path
from app.document_review_path import graph_review_snapshot, review_path
from app.nexent_review import LOCAL_DATA, ReviewError, run_nexent
from app.pathology_standards import (
    CORPUS_DATA, HANDOVER_INDEX_ID, SEARCH_TOOL, STANDARDS, checked_standards,
    handover_query, knowledge_search_scope, standard_source_uri, standards_query,
)
from pathology_kg import compare_graphs
from pathology_kg.graph import SLIDE_BLOCK
from pathology_kg.handover import LEGACY_PROFILE, ReviewedMapping, handover_comparison_fields
from pathology_kg.model import digest
from pathology_kg.relay import build_relay_graph, institution_key, verified_fields
from pathology_relay.linkage.case_chain import link_documents
from pathology_relay.linkage.case_chain import LINKAGE_RULE_VERSION, OCR_CONFIDENCE_FLOOR

router = APIRouter(prefix="/api/v1/cases/{case_id}", tags=["病理资料提取与核验"])
logger = logging.getLogger(__name__)
extraction_path = "/documents/{document_id}/versions/{version}/extraction"
backend_directory = Path(__file__).resolve().parents[1]
analysis_slot = BoundedSemaphore()
agent_slot = BoundedSemaphore(2)
supported_types = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
    "image/png": ".png",
    "image/jpeg": ".jpg",
}
AssetRole = Literal["report", "requisition", "handover", "label"]


class ExtractionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: Literal["ch", "en"] = "ch"


class ExtractionInfo(BaseModel):
    document_id: UUID
    version: int
    sha256: str
    analyzed_at: UtcDatetime
    analysis: dict


class VerificationSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: AssetRole
    document_id: UUID
    version: Annotated[int, Field(ge=1, le=2_147_483_647)]


class VerificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: Annotated[list[VerificationSource], Field(min_length=1, max_length=4)]


class GraphRecheckInput(VerificationInput):
    confirmation: IssueCloseInput | None = None
    evidence_sha256: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")] | None = None


def extraction_info(record: CaseDocumentVersion, result: DocumentExtraction) -> ExtractionInfo:
    return ExtractionInfo(
        document_id=record.document_id, version=record.version, sha256=record.sha256,
        analyzed_at=result.analyzed_at, analysis=result.result,
    )


@router.post(extraction_path, response_model=ExtractionInfo, summary="提取指定版本的病理资料")
def extract_document(
    case_id: UUID, document_id: UUID, version: VersionNumber, payload: ExtractionConfig,
    identity: AuthenticatedSession, credential: SessionCredential, db: DatabaseSession, response: Response,
) -> ExtractionInfo:
    account = lock_session_account(identity, credential, db)
    require_patient(account.role)
    record, path = readable_version(db, case_id, document_id, version, account)
    extension = supported_types.get(record.media_type)
    if extension is None:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "资料提取支持 PDF、XLSX、JPG 和 PNG")
    version_id = record.id
    mapping = current_mapping(db) if extension == ".xlsx" else None
    started_at = db.scalar(select(func.clock_timestamp()))
    db.commit()
    if not analysis_slot.acquire(blocking=False):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "正在处理另一份资料，请稍后重试",
                            headers={"Retry-After": "3"})
    try:
        with TemporaryDirectory(prefix="pathology-extraction-") as directory:
            result_path = Path(directory) / "result.json"
            subprocess.run(
                [sys.executable, "-m", "app.extraction_worker", str(result_path)],
                input=json.dumps({
                    "path": str(path), "extension": extension, "language": payload.language,
                    "model": os.getenv("PATHOLOGY_OLLAMA_MODEL", ""),
                    "handover_aliases": mapping.aliases if mapping else None,
                }).encode("utf-8"),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=backend_directory, timeout=180, check=True,
            )
            analysis = json.loads(result_path.read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, "资料提取超时，可稍后重试") from None
    except (OSError, subprocess.CalledProcessError, ValueError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "资料提取失败，请检查文件和解析环境") from None
    finally:
        analysis_slot.release()

    account = lock_session_account(identity, credential, db)
    require_patient(account.role)
    record, _ = readable_version(db, case_id, document_id, version, account)
    statement = insert(DocumentExtraction).values(version_id=version_id, result=analysis)
    db.execute(statement.on_conflict_do_update(
        index_elements=[DocumentExtraction.version_id],
        set_={"result": statement.excluded.result, "analyzed_at": func.clock_timestamp()},
        where=DocumentExtraction.analyzed_at <= started_at,
    ))
    result = extraction_info(record, db.get_one(DocumentExtraction, version_id))
    db.commit()
    response.headers["Cache-Control"] = "private, no-store"
    return result


@router.get(extraction_path, response_model=ExtractionInfo, summary="查看指定版本的提取结果")
def get_extraction(
    case_id: UUID, document_id: UUID, version: VersionNumber, account: AuthenticatedAccount,
    db: DatabaseSession, response: Response,
) -> ExtractionInfo:
    record, _ = readable_version(db, case_id, document_id, version, account)
    result = db.get(DocumentExtraction, record.id)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "该版本尚未提取", headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "private, no-store"
    return extraction_info(record, result)


@router.post("/document-verifications", summary="核对报告、送检单、交接表和切片标签")
def verify_documents(
    case_id: UUID, payload: VerificationInput, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
    include_graph: Annotated[bool, Query(description="返回病例证据图谱")] = False,
    compare_mappings: Annotated[bool, Query(description="固定原件和提取结果，对比两版字段映射")] = False,
    mapping_version: Annotated[MappingVersion | None, Query(description="用于建图的已发布映射版本")] = None,
    baseline_mapping_version: Annotated[MappingVersion | None, Query(description="用于对比的已发布映射版本")] = None,
    preview_header: Annotated[str | None, Query(min_length=1, max_length=80, description="预演现有候选的建图影响")] = None,
) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    return build_verification(
        case_id, payload, account, db,
        include_graph=include_graph or compare_mappings or mapping_version is not None or baseline_mapping_version is not None or preview_header is not None,
        compare_mappings=compare_mappings or baseline_mapping_version is not None,
        mapping_version=mapping_version, baseline_mapping_version=baseline_mapping_version, preview_header=preview_header,
    )


def build_verification(case_id, payload, account, db, *, include_graph=False, compare_mappings=False,
                       mapping_version=None, baseline_mapping_version=None, preview_header=None) -> dict:
    allowed = accessible_cases(account.id, account.role).where(CaseRecord.id == case_id)
    if db.scalar(allowed.with_only_columns(CaseRecord.id)) is None:
        raise case_not_found()
    roles = {source.role for source in payload.sources}
    documents = {source.document_id for source in payload.sources}
    if len(roles) != len(payload.sources) or len(documents) != len(payload.sources):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "每个角色和资料只能选择一次")
    versions = [(source.document_id, source.version) for source in payload.sources]
    rows = db.execute(
        select(CaseDocumentVersion, DocumentExtraction, CaseDocument.latest_version, CaseDocument.source_hospital)
        .join(CaseDocument, CaseDocument.id == CaseDocumentVersion.document_id)
        .outerjoin(DocumentExtraction, DocumentExtraction.version_id == CaseDocumentVersion.id)
        .where(
            CaseDocument.case_id == case_id, allowed.exists(),
            tuple_(CaseDocumentVersion.document_id, CaseDocumentVersion.version).in_(versions),
        )
    ).all()
    if len(rows) != len(payload.sources):
        raise document_not_found()
    stored = {(record.document_id, record.version): (record, result, latest, hospital)
              for record, result, latest, hospital in rows}
    sources = {}
    assets = []
    graph_assets = []
    incomplete = []
    handover_rows = []
    for source in payload.sources:
        record, extraction, latest, hospital = stored[source.document_id, source.version]
        extension = supported_types.get(record.media_type)
        permitted = {"handover": {".xlsx"}, "label": {".jpg", ".png"}}.get(source.role, {".pdf"})
        if extension not in permitted:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "资料格式与核验角色不匹配")
        analysis = extraction.result if extraction is not None else {}
        analysis_status = analysis.get("status", "not_analyzed")
        source_provenance = analysis.get("source_provenance", "user_uploaded_unclassified")
        extraction_provenance = analysis.get(
            "extraction_provenance", "system_extraction" if analysis_status == "completed" else "not_extracted"
        )
        sources[source.role] = {
            **source.model_dump(), "filename": record.filename, "sha256": record.sha256,
            "analysis_status": analysis_status, "is_latest": source.version == latest,
            "source_provenance": source_provenance,
            "extraction_provenance": extraction_provenance,
        }
        if analysis_status != "completed":
            incomplete.append(source.role)
        fields = analysis.get("fields")
        if source.role == "handover" and analysis_status == "completed":
            handover_rows = analysis.get("kg_handover_rows") or []
        assets.append({"role": source.role, "fields": fields})
        graph_assets.append({
            "role": source.role, "document_id": str(record.document_id), "version": record.version,
            "source_org": hospital, "analysis": analysis, "sha256": record.sha256,
            "analyzed_at": extraction.analyzed_at.isoformat() if extraction else None,
        })
    graph = None
    if include_graph or handover_rows:
        mapping = mapping_by_version(db, mapping_version) if mapping_version else current_mapping(db)
        graph = build_relay_graph(str(case_id), graph_assets, mapping=mapping)
        graph.setdefault("versions", {})["document_linkage_rules"] = LINKAGE_RULE_VERSION
        if handover_rows:
            locations = {
                (proof["ref"]["locator"]["sheet"], proof["ref"]["locator"]["row"])
                for edge in graph["edges"] if edge["relation"] == SLIDE_BLOCK and edge["status"] == "confirmed"
                for proof in edge["evidence"] if proof["ref"]["locator"]["kind"] == "table_row"
            }
            selected_rows = [row for row in handover_rows if (row["locator"]["sheet"], row["locator"]["row"]) in locations]
            next(asset for asset in assets if asset["role"] == "handover")["fields"] = handover_comparison_fields(
                selected_rows, mapping.headers,
            )
    result = link_documents(assets)
    if result["verification_status"] == "verified" and incomplete:
        result.update(verification_status="needs_review", auto_confirm=False, reason="extraction_incomplete")
    for relation in result["relations"]:
        for evidence in relation["evidence"]:
            source = sources[evidence["role"]]
            evidence.update(document_id=source["document_id"], version=source["version"])
            evidence["locator"] = evidence_locator(evidence)
    if graph is not None:
        fields = {"status": result["verification_status"], "reason": result["reason"]}
        graph["document_verification"] = fields
        graph["evidence_provenance"] = {
            "validation_scope": "internal_test" if any(
                item["source_provenance"] == "internal_generated" for item in sources.values()
            ) else "public_data_or_user_upload",
            "contains_internal_generated_documents": any(
                item["source_provenance"] == "internal_generated" for item in sources.values()
            ),
            "source_classes": sorted({item["source_provenance"] for item in sources.values()}),
            "extraction_classes": sorted({item["extraction_provenance"] for item in sources.values()}),
        }
        result["field_verification"] = fields
        graph["cross_hospital_paths"] = confirmed_cross_hospital_paths(graph)
        graph["review_action"] = cross_hospital_action(graph)
        graph["supplement"] = graph_supplement(graph)
        apply_graph_decision(result, graph)
    if include_graph:
        result["case_graph"] = graph
        if compare_mappings:
            baseline = (mapping_by_version(db, baseline_mapping_version) if baseline_mapping_version
                        else previous_mapping(db, mapping))
            previous = build_relay_graph(str(case_id), graph_assets, mapping=baseline)
            result["mapping_diff"] = mapping_impact(previous, graph)
        if preview_header is not None:
            if account.role != "doctor":
                raise HTTPException(403, "只有获授权的医生可以预演映射候选")
            candidate = next((item for item in graph["mapping_candidates"]
                              if item["header"] == preview_header and item["status"] == "proposed"), None)
            if candidate is None or mapping.version == LEGACY_PROFILE:
                raise HTTPException(422, "所选资料和映射版本中找不到可预演的候选")
            hypothetical = ReviewedMapping(mapping.version + "/preview", {
                **mapping.aliases, preview_header: {"field": candidate["suggested_field"]},
            })
            preview = build_relay_graph(str(case_id), graph_assets, mapping=hypothetical)
            result["mapping_preview"] = {"candidate": candidate, **mapping_impact(graph, preview)}
    has_internal_generated_documents = any(
        item["source_provenance"] == "internal_generated" for item in sources.values()
    )
    validation_scope = "internal_test" if has_internal_generated_documents else "source_documents"
    recommendation = document_review_advice(result, sources, incomplete, graph)
    return {
        "case_id": case_id, **result, "sources": list(sources.values()), "incomplete_sources": incomplete,
        "validation_scope": validation_scope,
        "decision_method": {
            "algorithm_version": LINKAGE_RULE_VERSION,
            "institution_matching": "NFKC Unicode normalization, separator removal, and exact full-name equality with a narrow pathology-department suffix rule",
            "identifier_matching": "Exact normalized value sets within the selected source documents",
            "low_confidence_label_threshold": OCR_CONFIDENCE_FLOOR,
            "abstention_policy": "Missing, ambiguous, conflicting, or low-confidence evidence cannot auto-confirm the relation",
            "human_review_required": True,
        },
        "recommendation": recommendation,
    }


def apply_graph_decision(result, graph):
    action = graph["review_action"]
    if action == "review_originals":
        state = "cross_hospital_confirmed" if graph["cross_hospital_paths"] else "same_hospital_confirmed"
        status, reason = "verified", None
    elif action == "resolve_conflict":
        state = status = "conflict"
        reason = "graph_conflict"
    else:
        state = "needs_review"
        status = result["verification_status"]
        if status not in {"insufficient_evidence", "needs_review"}:
            status = "needs_review"
        reason = "handover_missing" if result["reason"] == "handover_missing" else "graph_evidence_missing"
    result.update(
        graph_verification=state, verification_status=status, reason=reason, auto_confirm=status == "verified",
        supplement_status="pending_supplement" if graph["supplement"] else None,
        note="病例结论依据当前所选原件的可追溯证据链，仍需医生复核。",
    )


def mapping_impact(before, after):
    return {
        **compare_graphs(before, after),
        "before_action": cross_hospital_action(before),
        "after_action": cross_hospital_action(after),
        "before_path_count": len(confirmed_cross_hospital_paths(before)),
        "after_path_count": len(confirmed_cross_hospital_paths(after)),
    }


@router.post("/document-verifications/graph-supplements", response_model=IssueInfo,
             status_code=201, responses={200: {"model": IssueInfo, "description": "返回已有的补件待办"}},
             summary="从跨院证据缺口发起补件")
def open_graph_supplement(
    case_id: UUID, payload: VerificationInput, account: LockedSessionAccount, db: DatabaseSession, response: Response,
) -> IssueInfo:
    lock_doctor_case(db, case_id, account.id, account.role)
    result = build_verification(case_id, payload, account, db, include_graph=True)
    if any(not source["is_latest"] for source in result["sources"]):
        raise HTTPException(409, "请选择资料最新版后再发起补件")
    graph = result["case_graph"]
    supplement = graph["supplement"]
    if supplement is None:
        raise HTTPException(409, "当前核验没有可发起补件的跨院证据缺口")
    synchronized_sources = sorted(payload.model_dump(mode="json")["sources"], key=lambda source: source["role"])
    context = {
        "sources": synchronized_sources,
        "requested_roles": [item["role"] for item in supplement["requested"]],
        "reason_refs": supplement["reason_refs"],
        "mapping_version": graph["versions"]["field_mapping"],
        "input_sha256": graph["versions"]["relay_input_sha256"],
        "requirements": supplement["requested"],
    }
    slide = next((node for node in graph["nodes"] if node["kind"] == "slide"), None)
    if slide:
        fields = slide["observations"][0].get("field_evidence", {})
        context["observed_slide"] = {
            field: evidence["value"] for field, evidence in verified_fields(fields, "label").items()
        }
    existing = db.scalar(
        issues_for_case(case_id).where(
            CaseIssue.closed_at.is_(None),
            CaseIssue.graph_context["sources"] == synchronized_sources,
            CaseIssue.graph_context["requested_roles"] == context["requested_roles"],
        ).order_by(CaseIssue.opened_at.desc(), CaseIssue.id.desc()).limit(1)
    )
    if existing:
        response.status_code = 200
        response.headers["Cache-Control"] = "private, no-store"
        return IssueInfo.model_validate(existing)
    return save_issue(db, case_id, account.id, supplement["draft"], response, graph_context=context)


@router.post("/issues/{issue_id}/graph-recheck", summary="用该待办补交的版本重新核验跨院图谱")
def recheck_graph_supplement(
    case_id: UUID, issue_id: UUID, payload: GraphRecheckInput, account: LockedSessionAccount, db: DatabaseSession,
    response: Response,
) -> dict:
    lock_doctor_case(db, case_id, account.id, account.role)
    issue = require_issue(db.scalar(issues_for_case(case_id).where(CaseIssue.id == issue_id)))
    context = issue.graph_context
    if context is None:
        raise HTTPException(409, "此待办未关联跨院图谱核验")
    original = {item["role"]: VerificationSource.model_validate(item) for item in context["sources"]}
    requested = set(context["requested_roles"])
    replacements = {item.role: item for item in payload.sources}
    if len(replacements) != len(payload.sources) or not replacements.keys() <= requested:
        raise HTTPException(422, "请选择待办要求补交的资料角色，每个角色选一个版本")
    versions = [(source.document_id, source.version) for source in replacements.values()]
    submitted = set(db.execute(
        select(CaseDocumentVersion.document_id, CaseDocumentVersion.version)
        .join(CaseIssueSubmission, CaseIssueSubmission.version_id == CaseDocumentVersion.id)
        .where(CaseIssueSubmission.issue_id == issue_id,
               tuple_(CaseDocumentVersion.document_id, CaseDocumentVersion.version).in_(versions))
    ).tuples().all())
    if submitted != set(versions):
        raise HTTPException(422, "重核验仅接受通过本待办提交的资料版本")
    selection = VerificationInput(sources=list({**original, **replacements}.values()))
    result = build_verification(case_id, selection, account, db, include_graph=True)
    response.headers["Cache-Control"] = "private, no-store"
    graph = result["case_graph"]
    paths = graph["cross_hospital_paths"]
    original_slide = context.get("observed_slide", {})
    current_slide = next((node for node in graph["nodes"] if node["kind"] == "slide"), {})
    slide_changed = (
        ("slide_id" in original_slide and current_slide.get("number") != original_slide["slide_id"])
        or ("pathology_id" in original_slide and current_slide.get("scope") != original_slide["pathology_id"])
        or ("institution" in original_slide and
            institution_key(current_slide.get("issuing_org") or "") != institution_key(original_slide["institution"]))
    )
    confirmed = result["graph_verification"] == "cross_hospital_confirmed" and not slide_changed
    evidence_sha256 = digest(graph["versions"])
    if payload.confirmation is not None:
        if issue.closed_at is not None:
            raise HTTPException(409, "该跨院补件待办已确认")
        if not confirmed:
            raise HTTPException(409, "跨院交接证据仍待核对，暂不能确认")
        if payload.evidence_sha256 != evidence_sha256:
            raise HTTPException(409, "证据提取结果已更新，请重新核验后确认")
        edge_ids = {edge_id for path in paths for edge_id in path["edge_ids"]}
        node_ids = {node_id for path in paths for node_id in path["node_ids"]}
        issue.graph_context = {**context, "confirmation": {
            "sources": selection.model_dump(mode="json")["sources"], "versions": graph["versions"],
            "paths": paths, "nodes": [node for node in graph["nodes"] if node["id"] in node_ids],
            "edges": [edge for edge in graph["edges"] if edge["id"] in edge_ids],
        }}
        close_loaded_issue(db, issue, account.id, payload.confirmation, response)
    return {
        "issue_id": issue_id,
        "status": "confirmed" if confirmed else "needs_review",
        "evidence_sha256": evidence_sha256,
        "recheck_reason": "original_slide_not_matched" if paths and slide_changed else None,
        "baseline": context,
        **result,
    }


@router.post("/document-verifications/agent", summary="在 Nexent 核对所选病例资料")
def agent_verify_documents(
    case_id: UUID, payload: VerificationInput, account: AuthenticatedAccount, db: DatabaseSession, response: Response,
    include_graph: Annotated[bool, Query(description="同时使用 MCP 追溯病例证据图谱")] = False,
    mapping_version: Annotated[MappingVersion | None, Query(description="用于建图的已发布映射版本")] = None,
    compare_mappings: Annotated[bool, Query(description="固定资料并对比前一版映射")] = False,
) -> dict:
    grant = doctor_grant_at(db, case_id, account.id, account.role)
    if grant is None:
        raise case_not_found()
    include_graph = include_graph or mapping_version is not None or compare_mappings
    result = build_verification(case_id, payload, account, db, include_graph=include_graph,
                                mapping_version=mapping_version, compare_mappings=compare_mappings)
    db.rollback()
    evidence, path, refs = review_path(result)
    fields = result.get("field_verification", {"status": result["verification_status"], "reason": result["reason"]})
    expected = {
        "priority": {"conflict": "high", "verified": "routine"}.get(fields["status"], "pending"),
        "validation_scope": result["validation_scope"],
        **fields,
        "fields": sorted(
            row["field"] for row in result["relations"] if row["verification_status"] in ("conflict", "needs_review")
        ),
        "basis_refs": refs,
        "receipts": evidence["receipts"],
    }
    graph_refs = {}
    knowledge_hits = set()
    workflow_sources = {}
    if include_graph:
        evidence["graph"], expected["graph"], graph_refs = graph_review_snapshot(result["case_graph"])
        evidence["graph"]["validation_scope"] = result["validation_scope"]
        expected["graph"]["validation_scope"] = result["validation_scope"]
        evidence["manifest"]["graph_available"] = True
        knowledge_index_names, knowledge_document_paths, workflow_sources = knowledge_search_scope()
    evidence["decision_contract"] = expected
    if not agent_slot.acquire(blocking=False):
        raise HTTPException(429, "Nexent 正在处理其他核验，请稍后重试")
    ticket = None
    trace = {"status": "unavailable", "tools": [], "conversation_id": None}
    try:
        key = os.getenv("PATHOLOGY_NEXENT_API_KEY") or (LOCAL_DATA / "nexent-runtime.key").read_text(encoding="ascii").strip()
        if not key:
            raise ReviewError("nexent_credential_unavailable")
        ticket = publish_evidence(case_id, account.id, grant, evidence)
        calls = [
            'print(read_skill_md(skill_name="pathology-document-verification"))',
            f'print({TOOL}(ticket="{ticket}"))',
        ]
        if receipts := sorted(evidence["receipts"]):
            calls.append(f'print({COMPARE_TOOL}(ticket="{ticket}", relation_refs={receipts!r}))')
        graph_query = ""
        tool_params = None
        if include_graph:
            calls.append(f'print({GRAPH_TOOL}(ticket="{ticket}"))')
            query, applicable = standards_query(result["case_graph"], expected["graph"]["action"])
            calls.append(f"print({SEARCH_TOOL}(query={query!r}))")
            if HANDOVER_INDEX_ID and workflow_sources:
                calls.append(f"print({SEARCH_TOOL}(query={handover_query(expected['graph']['action'])!r}))")
            tool_params = {
                "agents": {
                    "pathology_document_review": {
                        "tools": {
                            "knowledge_base_search": {
                                "index_names": knowledge_index_names,
                                "document_paths": knowledge_document_paths,
                            }
                        }
                    }
                }
            }
            graph_query = (
                " Include graph.report_paths, graph.finding_refs, graph.action and graph.receipt as specified in the skill."
                " Add standard_ref at the top level. Use one identifier at the start of a retrieved standards title"
                " that supports the action, or null if no result applies. Never cite a case identifier as a standard."
                " Use knowledge-base workflow guidance only as internal process context, never as a hospital fact"
                " or an industry standard. Identify it as internal_test when reporting it."
            )
        query_payload = {
            "agent_name": "pathology_document_review",
            "query": "Execute these tool calls in one Python step using the platform's exact code delimiters.\n"
                     "<code>\n" + "\n".join(calls) + "\n</code>\n"
                     "Then apply the skill to the returned evidence. Final answer must be a JSON object with "
                     "validation_scope, priority, status, reason, fields, basis_refs and receipts."
                     + graph_query,
            "final_answer_mode": "complete",
        }
        if tool_params is not None:
            query_payload["tool_params"] = tool_params
        conversation, answer, tools = run_nexent(query_payload, api_key=key, timeout=110,
           tracked_tools=frozenset({TOOL, COMPARE_TOOL, GRAPH_TOOL, DECISION_TOOL, "read_skill_md", SEARCH_TOOL}),
           knowledge_hits=knowledge_hits if include_graph else None)
        trace.update(status="unverified", tools=sorted(tools), conversation_id=conversation)
        candidate = answer.strip()
        if fenced := re.search(r"\`\`\`(?:json)?\s*(\{.*?\})\s*\`\`\`", candidate, flags=re.S):
            candidate = fenced[1]
        decoded = json.loads(candidate.removeprefix("最终回答：").strip())
        standard_ref = decoded.pop("standard_ref", None) if include_graph and isinstance(decoded, dict) else None
        required = {TOOL, "read_skill_md"}
        required.add(DECISION_TOOL)
        if evidence["receipts"]:
            required.add(COMPARE_TOOL)
        if include_graph:
            required.add(GRAPH_TOOL)
            required.add(SEARCH_TOOL)
        if required <= tools and decoded == expected:
            trace["status"] = "checked"
            if include_graph:
                trace["graph_action"] = decoded["graph"]["action"]
                if SEARCH_TOOL in tools:
                    trace["standards"] = checked_standards(standard_ref, knowledge_hits, applicable)
    except ReviewError as error:
        logger.warning("Nexent document verification failed: %s", error)
    except (OSError, ValueError) as error:
        logger.warning("Nexent document verification failed: %s", type(error).__name__)
    finally:
        try:
            if ticket:
                ticket_path(ticket).unlink(missing_ok=True)
        finally:
            agent_slot.release()
    if doctor_grant_at(db, case_id, account.id, account.role) != grant:
        raise case_not_found()
    if build_verification(case_id, payload, account, db, include_graph=include_graph,
                          mapping_version=mapping_version, compare_mappings=compare_mappings) != result:
        raise HTTPException(409, "核验期间资料或提取结果已变化，请重新核验")
    response.headers["Cache-Control"] = "private, no-store"
    if include_graph:
        trace["graph_refs"] = graph_refs
        trace["standards_version"] = CORPUS_DATA["version"]
        standard_sources = {standard_source_uri(entry) for entry in STANDARDS.values()}
        standard_hits = sorted({(filename, url) for filename, url, _ in knowledge_hits if url in standard_sources})
        workflow_hits = sorted({(filename, url) for filename, url, _ in knowledge_hits if url in workflow_sources})
        trace["standards_status"] = "checked" if trace.get("standards") else "unverified"
        trace["standards_retrieved"] = len(standard_hits)
        trace["workflow_knowledge"] = {
            "status": (
                "retrieved" if workflow_hits else
                "search_not_executed" if SEARCH_TOOL not in trace.get("tools", []) else
                "no_match" if workflow_sources else
                "scope_unavailable"
            ),
            "validation_scope": "internal_test",
            "sources": [
                {**workflow_sources[url], "filename": filename}
                for filename, url in workflow_hits
            ],
        }
    return {**result, "nexent": {**trace, "basis_refs": refs}, "evidence_path": path}


def evidence_locator(evidence: dict) -> dict:
    if evidence["role"] == "label":
        return {"kind": "file"}
    if evidence.get("sheet") and (cell := re.match(r"^[A-Z]+([1-9][0-9]*)", evidence.get("cell_range") or "")):
        return {"kind": "table_row", "sheet": evidence["sheet"], "row": int(cell[1])}
    if evidence.get("page") is not None:
        return {"kind": "pdf_page", "page": evidence["page"]}
    return {"kind": "file"}
