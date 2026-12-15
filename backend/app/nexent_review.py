"""Run an evidence-checked Nexent review for the approved public case."""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError

from app.public_case_mcp import PUBLIC_DATA, PublicScope, approved_scopes, read_inventory, registration_path


LOCAL_DATA = PUBLIC_DATA
AGENT = "pathology_evidence_review"
REQUIRED_TOOLS = {"lookup_public_pathology_evidence", "knowledge_base_search"}
QUERY = """核验公开病例 {case_code}。先执行并打印两次工具结果：
inventory = lookup_public_pathology_evidence(case_code="{case_code}")
print(inventory)
print(knowledge_base_search(query="{case_code} 组织材料编号差异与复核结论 切片 GDC 组织材料登记 slides"))
读取 MCP 返回的 gdc_registration 对象，用同病例知识库摘要核对 sample_code、portion_code 和 slide_code。
字段齐全且与检索结果相符时，将 gdc_registration 对象完整复制为最终答案，输出标准 JSON。保留 case_code、report_pages、sample_code、portion_code、slide_code。
编号对应段一致或有差异都应返回完整编号。缺少证据时说明无法核验。"""


class ReviewError(Exception):
    """A review failure that can be reported without exposing upstream content."""


def load_public_scope(*, case_id: UUID | None = None, case_code: str | None = None) -> PublicScope:
    try:
        for scope in approved_scopes():
            if (case_id is None or scope.case_id == case_id) and (case_code is None or scope.case_code == case_code):
                return scope
    except (OSError, ValidationError):
        raise ReviewError("public_scope_unavailable") from None
    raise ReviewError("outside_public_scope")


@dataclass(frozen=True)
class EvidenceSnapshot:
    scope: PublicScope
    inventory: dict
    registration: dict
    registration_sha256: str

    @property
    def digest(self) -> str:
        payload = json.dumps(
            [self.scope.model_dump(mode="json"), self.inventory, self.registration_sha256], sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()


def capture_evidence(scope: PublicScope) -> EvidenceSnapshot:
    try:
        raw = registration_path(scope).read_bytes()
        registration = json.loads(raw)
    except (OSError, ValueError):
        raise ReviewError("public_evidence_unavailable") from None
    return EvidenceSnapshot(scope, read_inventory(scope), registration, hashlib.sha256(raw).hexdigest())


class ReviewCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    case_code: str
    report_pages: list[int]
    sample_code: str
    portion_code: str
    slide_code: str


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def gdc_registration_source(case_id: str, *, expanded: bool) -> str:
    fields = "samples,samples.portions,samples.portions.slides" if expanded else "samples.portions.slides"
    return f"https://api.gdc.cancer.gov/cases/{UUID(case_id)}?expand={fields}"


def run_agent(
    case_code: str, *, api_key: str, model_id: int | None = None, knowledge_paths: list[str] | None = None,
    knowledge_hits: set[tuple[str, str, str]] | None = None,
) -> tuple[int, str, set[str]]:
    payload = {"agent_name": AGENT, "query": QUERY.format(case_code=case_code), "final_answer_mode": "complete"}
    if knowledge_paths:
        payload["tool_params"] = {
            "agents": {AGENT: {"tools": {"knowledge_base_search": {"document_paths": knowledge_paths}}}}
        }
    if model_id is not None:
        payload["model_id"] = model_id
    return run_nexent(payload, api_key=api_key, knowledge_hits=knowledge_hits)


def run_nexent(
    payload: dict, *, api_key: str, timeout: int = 240, tracked_tools: frozenset[str] = frozenset(REQUIRED_TOOLS),
    knowledge_hits: set[tuple[str, str, str]] | None = None,
) -> tuple[int, str, set[str]]:
    request = Request(
        "http://127.0.0.1:5013/nb/v1/chat/run",
        json.dumps(payload).encode(),
        {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "Accept": "text/event-stream"},
    )
    conversation_id = None
    answer = None
    tools_called = set()
    deadline = time.monotonic() + timeout
    try:
        with build_opener(NoRedirect()).open(request, timeout=45) as response:
            if response.headers.get_content_type() != "text/event-stream":
                raise ReviewError("nexent_unexpected_response")
            for raw in iter(lambda: response.readline(512_001), b""):
                if time.monotonic() > deadline:
                    raise ReviewError("nexent_timeout")
                if len(raw) > 512_000:
                    raise ReviewError("nexent_event_too_large")
                if not raw.startswith(b"data:"):
                    continue
                data = raw[5:].strip()
                if data == b"[DONE]":
                    break
                event = json.loads(data)
                kind = event.get("type")
                content = event.get("content")
                if kind == "conversation_created" and isinstance(content, dict):
                    conversation_id = content.get("conversation_id")
                if kind == "tool" and event.get("tool_name") in tracked_tools:
                    tools_called.add(event["tool_name"])
                if kind == "search_content" and knowledge_hits is not None:
                    results = json.loads(content) if isinstance(content, str) else content
                    if isinstance(results, list):
                        for hit in results:
                            if isinstance(hit, dict) and hit.get("search_type") == "knowledge_base_search":
                                filename, url = hit.get("filename"), hit.get("url")
                                sign, index = hit.get("tool_sign"), hit.get("cite_index")
                                if isinstance(filename, str) and isinstance(url, str):
                                    marker = f"{sign}{index}" if isinstance(sign, str) and type(index) is int else ""
                                    knowledge_hits.add((filename, url, marker))
                if kind == "error":
                    raise ReviewError("nexent_run_failed")
                # In complete mode Nexent delivers only the committed root answer.
                if kind == "final_answer":
                    if answer is not None or not isinstance(content, str):
                        raise ReviewError("nexent_ambiguous_answer")
                    answer = content
    except HTTPError as exc:
        raise ReviewError(f"nexent_http_{exc.code}") from None
    except (OSError, URLError) as exc:
        raise ReviewError("nexent_transport_failed") from exc
    except (ValueError, AttributeError) as exc:
        raise ReviewError("nexent_invalid_stream") from exc
    if type(conversation_id) is not int or not answer:
        raise ReviewError("nexent_incomplete_answer")
    return conversation_id, answer, tools_called


def gdc_file_id(source_url: str) -> str:
    parts = urlsplit(source_url)
    if parts.scheme != "https" or parts.netloc != "portal.gdc.cancer.gov" or not parts.path.startswith("/files/"):
        raise ReviewError("unsupported_public_source")
    return str(UUID(parts.path.removeprefix("/files/")))


def registration_claims(scope: PublicScope, inventory: dict, registration: dict) -> tuple[dict, bool]:
    if (inventory["missing"] or inventory["relationship_basis"] != "registered_sample_code_only"
            or registration.get("error") or registration["case_submitter_id"] != scope.case_code):
        raise ReviewError("public_evidence_unavailable")
    documents = {item["type"]: item for item in inventory["documents"]}
    if len(documents) != len(inventory["documents"]):
        raise ReviewError("ambiguous_public_assets")
    report = documents["pathology_report"]
    report_id = gdc_file_id(report["source_url"])
    image_id = gdc_file_id(documents["slide_image"]["source_url"])
    relations = registration["relations"]
    report_samples = {
        row["target_entity"]["id"] for row in relations
        if row["relation_type"] == "report_associated_with_sample" and row["verification_status"] == "verified"
        and row["source_entity"]["id"] == report_id and row["target_entity"]["submitter_id"] == scope.sample_code
    }
    portions = {
        row["target_entity"]["id"] for row in relations
        if row["relation_type"] == "sample_has_gdc_portion" and row["verification_status"] == "verified"
        and row["source_entity"]["id"] in report_samples
    }
    slides = {
        row["source_entity"]["id"] for row in relations
        if row["relation_type"] == "gdc_slide_has_image_file" and row["verification_status"] == "verified"
        and row["target_entity"]["id"] == image_id
    }
    relations_for_slide = {
        (row["source_entity"]["submitter_id"], row["target_entity"]["submitter_id"], row["verification_status"])
        for row in relations
        if row["relation_type"] == "gdc_portion_has_slide" and row["verification_status"] in ("verified", "conflict")
        and row["source_entity"]["id"] in portions and row["target_entity"]["id"] in slides
    }
    if len(relations_for_slide) != 1 or not report["report_pages"]:
        raise ReviewError("public_evidence_unavailable")
    portion, slide, status = relations_for_slide.pop()
    return {
        "case_code": scope.case_code,
        "report_pages": report["report_pages"],
        "sample_code": scope.sample_code,
        "portion_code": portion,
        "slide_code": slide,
    }, status == "conflict"


def verify_answer(answer: str, expected: dict, *, markers: frozenset[str] = frozenset()) -> dict:
    body = answer.strip()
    citation = re.search(r"\[\[([a-zA-Z]+[0-9]+)\]\]$", body)
    if citation and citation[1] in markers:
        body = body[:citation.start()].rstrip()
    fenced = re.fullmatch(r"```(?:json)?\s+(.*?)\s*```", body, flags=re.DOTALL)
    if fenced:
        body = fenced.group(1)
    try:
        claims = ReviewCandidate.model_validate_json(body).model_dump()
    except ValidationError:
        raise ReviewError("nexent_invalid_review_format") from None
    mismatches = sorted(key for key in expected if claims[key] != expected[key])
    if mismatches:
        raise ReviewError("unverified_claims:" + ",".join(mismatches))
    return claims


def review_public_case(
    case_code: str, *, model_id: int | None = None, requested_digest: str | None = None,
) -> dict:
    scope = load_public_scope(case_code=case_code)
    snapshot = capture_evidence(scope)
    if requested_digest is not None and snapshot.digest != requested_digest:
        raise ReviewError("evidence_changed_before_review")
    expected, conflict = registration_claims(scope, snapshot.inventory, snapshot.registration)
    expanded = registration_path(scope).parent != PUBLIC_DATA
    registration_source = gdc_registration_source(snapshot.registration["case_id"], expanded=expanded)
    conversation_id = None
    tools_called = set()
    agent_error = None
    try:
        key = os.getenv("PATHOLOGY_NEXENT_API_KEY") or (LOCAL_DATA / "nexent-runtime.key").read_text(encoding="ascii").strip()
        if not key:
            raise ReviewError("nexent_credential_unavailable")
        hits = set()
        conversation_id, answer, tools_called = run_agent(
            case_code, api_key=key, model_id=model_id, knowledge_paths=[registration_source],
            knowledge_hits=hits,
        )
        if REQUIRED_TOOLS != tools_called:
            raise ReviewError("nexent_required_tool_call_missing")
        markers = frozenset(marker for _, url, marker in hits if url == registration_source)
        if not markers:
            raise ReviewError("nexent_registration_source_missing")
        verify_answer(answer, expected, markers=markers)
    except ReviewError as exc:
        agent_error = str(exc)
    except OSError:
        agent_error = "nexent_credential_unavailable"
    if capture_evidence(load_public_scope(case_code=case_code)).digest != snapshot.digest:
        raise ReviewError("evidence_changed_during_review")
    return {
        "agent": AGENT,
        "conversation_id": conversation_id,
        "tools_called": sorted(tools_called),
        "agent_status": "evidence_checked" if agent_error is None else "unverified",
        "agent_error": agent_error,
        "model_override_id": model_id,
        "status": "needs_human_review",
        "reason": "gdc_portion_slide_barcode_conflict" if conflict else "gdc_registration_consistent",
        "report_body_to_slide": "unconfirmed",
        "claims": expected,
        "document_evidence": [asset.model_dump(mode="json") for asset in scope.assets],
        "registration_source": registration_source,
        "registration_snapshot_sha256": snapshot.registration_sha256,
        "evidence_snapshot_sha256": snapshot.digest,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_code")
    parser.add_argument("--model-id", type=int)
    args = parser.parse_args()
    if args.model_id is not None and args.model_id <= 0:
        parser.error("--model-id must be positive")
    try:
        result = review_public_case(args.case_code, model_id=args.model_id)
    except ReviewError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
