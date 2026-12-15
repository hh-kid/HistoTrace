"""Read-only Nexent MCP for explicitly approved public case materials."""

import hmac
import json
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import select, tuple_
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from app.db import SessionLocal
from app.models import CaseDocument, CaseDocumentVersion, CaseSample, SampleEvidenceLink

PUBLIC_DATA = Path(__file__).resolve().parents[1] / ".local-mcp"


class PublicAsset(BaseModel):
    document_id: UUID
    version: int = Field(ge=1)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    role: Literal["pathology_report", "slide_image"]
    source_url: HttpUrl
    source_kind: Literal["original_report", "slide_thumbnail", "slide_tile"]


class PublicScope(BaseModel):
    case_id: UUID
    case_code: str = Field(pattern=r"^TCGA-[A-Z0-9]{2}-[A-Z0-9]{4}$")
    sample_code: str
    assets: list[PublicAsset] = Field(min_length=1, max_length=10)


def approved_scopes():
    yield PublicScope.model_validate_json((PUBLIC_DATA / "scope.json").read_bytes())
    for path in sorted((PUBLIC_DATA / "cohort").glob("*/scope.json")):
        yield PublicScope.model_validate_json(path.read_bytes())


def registration_path(scope: PublicScope) -> Path:
    cohort = PUBLIC_DATA / "cohort" / str(scope.case_id)
    return (cohort if (cohort / "scope.json").is_file() else PUBLIC_DATA) / "gdc-registration.json"


def read_inventory(scope: PublicScope) -> dict:
    approved = {(a.document_id, a.version, a.sha256): a for a in scope.assets}
    identities = tuple_(CaseDocument.id, CaseDocumentVersion.version, CaseDocumentVersion.sha256)
    query = (
        select(CaseDocument, CaseDocumentVersion)
        .join(CaseDocumentVersion, CaseDocumentVersion.document_id == CaseDocument.id)
        .where(CaseDocument.case_id == scope.case_id, identities.in_(list(approved)))
        .order_by(CaseDocument.document_type, CaseDocument.id)
    )
    with SessionLocal() as db, db.begin():
        documents = db.execute(query).all()
        version_ids = [version.id for _, version in documents]
        anchors = db.execute(
            select(SampleEvidenceLink.version_id, SampleEvidenceLink.locator)
            .join(CaseSample, CaseSample.id == SampleEvidenceLink.sample_id)
            .where(CaseSample.case_id == scope.case_id, CaseSample.sample_number == scope.sample_code,
                   SampleEvidenceLink.version_id.in_(version_ids))
        )
        pages_by_version: dict[UUID, set[int]] = {}
        for version_id, locator in anchors:
            if locator.get("kind") == "pdf_page" and type(locator.get("page")) is int:
                pages_by_version.setdefault(version_id, set()).add(locator["page"])
        items = []
        for document, version in documents:
            asset = approved[(document.id, version.version, version.sha256)]
            if document.document_type != asset.role:
                continue
            items.append({
                "document_id": str(document.id),
                "type": asset.role,
                "version": version.version,
                "source_kind": asset.source_kind,
                "source_url": str(asset.source_url),
                "report_pages": sorted(pages_by_version.get(version.id, set())),
                "sample_code": scope.sample_code if document.sample_number == scope.sample_code else None,
            })
    available_roles = {item["type"] for item in items}
    missing = sorted({asset.role for asset in approved.values()} - available_roles)
    matched_roles = {item["type"] for item in items if item["sample_code"] == scope.sample_code}
    matched_pair = {"pathology_report", "slide_image"} <= matched_roles
    return {"case_code": scope.case_code, "documents": items, "missing": missing,
            "source": "NCI GDC", "relationship_basis": "registered_sample_code_only" if matched_pair else "unconfirmed"}


def create_app(scope: PublicScope | None, token: str, allowed_host: str):
    from app.document_review_mcp import read_graph, read_manifest, read_relations, validate_decision
    from app.doctor_assistant_mcp import audit_multimodal_answer, lookup_pathology_standards as lookup_standards_catalog
    from pathology_kg.graph import BLOCK_SAMPLE, REPORT_SAMPLE, SLIDE_BLOCK
    from pathology_kg.ontology_builder import (
        ALGORITHM_VERSION, FIELD_LABELS, method_descriptor, rank_header_mapping,
    )
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp.types import ToolAnnotations

    server = FastMCP(
        "Pathology public evidence",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=[allowed_host]),
    )

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def read_document_review_evidence(ticket: str) -> dict:
        """Read selected document versions and available relation references without any relation outcome."""
        return read_manifest(ticket)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def query_document_review_relations(ticket: str, relation_refs: list[str]) -> dict:
        """Read scoped comparison inputs for selected references from the version manifest."""
        return read_relations(ticket, relation_refs)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def query_document_review_graph(ticket: str) -> dict:
        """Read ticket-scoped graph topology for multi-hop document review."""
        return read_graph(ticket)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def audit_document_review_paths(ticket: str) -> dict:
        """Deterministically trace each slide through confirmed block, sample, and report edges."""
        snapshot = read_graph(ticket)
        if snapshot.get("status") != "ok":
            return snapshot
        graph = snapshot
        nodes = {item.get("ref"): item for item in graph.get("nodes", []) if isinstance(item, dict)}
        edges = [item for item in graph.get("edges", []) if isinstance(item, dict)]
        findings = graph.get("findings", [])
        relation_plan = (
            (SLIDE_BLOCK, "source", "target"),
            (BLOCK_SAMPLE, "source", "target"),
            (REPORT_SAMPLE, "target", "source"),
        )
        paths = []
        slide_refs = sorted(ref for ref, node in nodes.items() if node.get("kind") == "slide")
        for slide_ref in slide_refs:
            frontier = [(slide_ref, [])]
            blockers = []
            for relation, anchor_key, next_key in relation_plan:
                next_frontier = []
                for anchor, path_edges in frontier:
                    candidates = [edge for edge in edges
                                 if edge.get("relation") == relation and edge.get(anchor_key) == anchor]
                    confirmed = [edge for edge in candidates if edge.get("status") == "confirmed"]
                    unconfirmed = [edge for edge in candidates if edge.get("status") != "confirmed"]
                    relevant_findings = [item for item in findings
                                         if isinstance(item, dict) and item.get("anchor") == anchor
                                         and item.get("relation") == relation]
                    if unconfirmed or relevant_findings or not confirmed:
                        blockers.append({
                            "at_node": anchor,
                            "relation": relation,
                            "status": "conflict" if any(item.get("status") == "conflict"
                                                          for item in [*unconfirmed, *relevant_findings]) else "needs_review",
                            "edge_refs": [item.get("ref") for item in unconfirmed if item.get("ref")],
                            "finding_refs": [item.get("ref") for item in relevant_findings if item.get("ref")],
                            "reason": "unconfirmed_or_conflicting_edge" if unconfirmed or relevant_findings
                            else "missing_edge",
                        })
                    for edge in confirmed:
                        next_frontier.append((edge.get(next_key), [*path_edges, edge]))
                frontier = next_frontier
                if not frontier:
                    break
            completed = [path for _, path in frontier if len(path) == len(relation_plan)]
            paths.append({
                "slide_ref": slide_ref,
                "report_paths": [[edge["ref"] for edge in path] for path in completed],
                "blocked": bool(blockers) or not completed,
                "blockers": blockers,
                "cross_hospital_transfer_refs": sorted({
                    edge["ref"] for path in completed for edge in path
                    if edge.get("cross_hospital_transfer") is True
                }),
            })
        return {
            "status": "ok",
            "algorithm": "confirmed-edge-path-gate/1.0",
            "receipt": graph.get("receipt"),
            "paths": paths,
            "decision_boundary": "Topology and edge status are recomputed from the ticket-scoped graph. This does not make a clinical diagnosis or authenticate material outside the selected source snapshot.",
        }

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def validate_document_review_decision(ticket: str, candidate: dict) -> dict:
        """Validate a proposed ticket-scoped decision, evidence references, and receipts."""
        return validate_decision(ticket, candidate)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def lookup_public_pathology_evidence(case_code: str) -> dict:
        """Read the indexed documents and evidence positions for an approved public TCGA case code."""
        try:
            code = case_code.strip().upper()
            if scope is None:
                return {"status": "outside_public_scope", "documents": []}
            approved = scope if code == scope.case_code else next(
                (item for item in approved_scopes() if item.case_code == code), None,
            )
            if approved is None:
                return {"status": "outside_public_scope", "documents": []}
            from app.nexent_review import ReviewError, capture_evidence, registration_claims

            try:
                snapshot = capture_evidence(approved)
                claims, conflict = registration_claims(approved, snapshot.inventory, snapshot.registration)
            except ReviewError:
                return {"status": "source_unavailable", "documents": []}
            return {"status": "ok", **snapshot.inventory, "gdc_registration": claims,
                    "portion_slide_barcode_status": "conflict" if conflict else "consistent"}
        except (SQLAlchemyError, ValueError, OSError):
            return {"status": "source_unavailable", "documents": []}

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def lookup_pathology_standards(topic: str, query: str = "", limit: int = 3) -> dict:
        """Retrieve up to five source-linked entries from the versioned pathology standards catalog."""
        try:
            return lookup_standards_catalog(topic=topic, query=query, limit=limit)
        except (OSError, ValueError, KeyError):
            return {"status": "catalog_unavailable", "entries": []}

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def rank_handover_header_candidates(header: str, contexts: list[str] | None = None,
                                        row_support: int = 0, header_frequency: int = 1,
                                        known_field: str | None = None) -> dict:
        """Rank an unfamiliar handover-table header with the versioned low-resource ontology method."""
        if (not isinstance(header, str) or not header.strip() or len(header) > 160
                or not isinstance(contexts, (list, type(None)))
                or (contexts is not None and (len(contexts) > 12 or any(
                    not isinstance(item, str) or len(item) > 240 for item in contexts
                )))
                or type(row_support) is not int or not 0 <= row_support <= 10000
                or type(header_frequency) is not int or not 1 <= header_frequency <= 10000):
            return {"status": "invalid_input", "decision": "abstain", "ranked_candidates": []}
        if known_field is not None and known_field not in FIELD_LABELS:
            return {"status": "invalid_input", "decision": "abstain", "ranked_candidates": []}
        result = rank_header_mapping(
            header.strip(), contexts or [], row_support=row_support,
            header_frequency=header_frequency, known_field=known_field,
        )
        return {
            "status": "candidate_ranking_only",
            "algorithm_version": ALGORITHM_VERSION,
            "method": method_descriptor(),
            "result": result,
            "publication": "human_review_required",
            "source_limit": "Ranking uses only the header and context supplied to this call. It does not establish a case identity or prove an original-document relationship.",
        }

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False))
    def audit_multimodal_answer_tool(answer: str, uncertainty_present: bool = False,
                                    cited_standard_ids: list[str] | None = None) -> dict:
        """Flag risky diagnostic/treatment wording, omitted uncertainty, or unknown standard IDs."""
        try:
            return audit_multimodal_answer(
                answer=answer,
                uncertainty_present=uncertainty_present,
                cited_standard_ids=cited_standard_ids,
            )
        except (OSError, ValueError, KeyError):
            return {"status": "audit_unavailable", "automatic_clinical_approval": False, "findings": []}

    app = server.streamable_http_app()

    async def require_bearer(request: Request, call_next):
        credentials = request.headers.getlist("authorization")
        expected = b"Bearer " + token.encode("ascii")
        if len(credentials) != 1 or not hmac.compare_digest(credentials[0].encode(), expected):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return await call_next(request)

    app.add_middleware(BaseHTTPMiddleware, dispatch=require_bearer)
    return app


def local_app():
    scope_dir = Path(__file__).resolve().parents[1] / ".local-mcp"
    scope_file = scope_dir / "scope.json"
    scope = PublicScope.model_validate_json(scope_file.read_bytes()) if scope_file.exists() else None
    token = (scope_dir / "token").read_text(encoding="ascii").strip()
    if len(token) < 32 or not token.isalnum():
        raise ValueError("A local MCP token is required")
    return create_app(scope, token, "127.0.0.1:8021")
