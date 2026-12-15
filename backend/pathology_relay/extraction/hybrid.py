"""Hybrid extraction. Rules own labeled fields; the local model only reads prose fields."""

from __future__ import annotations

import json
import time
from typing import Any

from pathology_relay.extraction.extractor import (
    LLMClient,
    _as_candidates,
    _message_text,
    _parse_json,
)
from pathology_relay.extraction.rules import extract_rules
from pathology_relay.extraction.semantic import apply_semantics
from pathology_relay.extraction.verifier import FIELDS, verify_extraction
from pathology_relay.parser.pii import scan_text

PROMPT_VERSION = "1.2.0"
WINDOW = 28
OVERLAP = 8
SEMANTIC_SYSTEM = """You extract two pathology fields from numbered text blocks.
Return one JSON object with keys diagnosis and specimen_site. Each value is a list of objects.
Each object has value, evidence_text, and block_ids.
Copy value and evidence_text verbatim from the blocks, including OCR errors. Do not correct spelling.
Do not invent text, pages, coordinates, or ids.
Use an empty list when the blocks do not state that field.
Do not return institution, pathology numbers, dates, cassette ids, or slide ids.
Never use a TCGA barcode or a header UUID as a field value.
"""
SEMANTIC_SCHEMA = {
    "type": "object",
    "properties": {
        "diagnosis": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "value": {"type": "string"},
                    "evidence_text": {"type": "string"},
                    "block_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["value", "evidence_text", "block_ids"],
            },
        },
        "specimen_site": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "value": {"type": "string"},
                    "evidence_text": {"type": "string"},
                    "block_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["value", "evidence_text", "block_ids"],
            },
        },
    },
    "required": ["diagnosis", "specimen_site"],
}


def extract_hybrid(parse_result: dict[str, Any], *, client: Any | None = None) -> dict[str, Any]:
    blocks = parse_result.get("blocks") or []
    text = "\n".join(str(block.get("text") or "") for block in blocks)
    privacy = scan_text(text)
    llm = client if client is not None else LLMClient.from_env()
    base = {
        "method": "hybrid",
        "mode": "hybrid",
        "model": getattr(llm, "model", None),
        "base_url_host": getattr(llm, "host", None),
        "privacy": privacy,
        "fields": None,
        "rejected": [],
        "error": None,
        "prompt_version": PROMPT_VERSION,
        "elapsed_ms": None,
        "raw_model_output": None,
        "llm_status": "not_run",
        "chunk_count": 0,
        "prompt_chars": 0,
        "output_chars": 0,
        "rule_notes": [],
    }
    if not blocks:
        base["status"] = "not_extracted"
        base["error"] = "no_text_blocks"
        return base
    rules = extract_rules(blocks)
    base["rule_notes"] = rules["notes"]
    structured = bool(blocks) and all(block.get("sheet") for block in blocks)
    if structured or parse_result.get("asset_type") in {"xlsx", "image"}:
        base["llm_status"] = "not_run"
        base["error"] = None
        base["status"] = "completed"
        base["fields"] = apply_semantics(rules["fields"], blocks)
        base["raw_model_output"] = None
        return base
    if not privacy["external_transfer_allowed"]:
        base["status"] = "blocked_privacy"
        base["error"] = "direct_identifier_found"
        base["llm_status"] = "not_run"
        return base
    if not getattr(llm, "configured", False):
        base["llm_status"] = "llm_unavailable"
        base["status"] = "completed"
        base["model"] = None
        base["fields"] = apply_semantics(rules["fields"], blocks)
        base["error"] = "llm_not_configured"
        return base
    windows = list(_windows(blocks))
    base["chunk_count"] = len(windows)
    started = time.perf_counter()
    raw_parts: list[str] = []
    proposals: list[dict[str, Any]] = []
    errors: list[str] = []
    prompt_chars = 0
    for window in windows:
        prompt = _prompt(window)
        prompt_chars += len(prompt)
        try:
            content = llm.complete_structured(SEMANTIC_SYSTEM, prompt, SEMANTIC_SCHEMA)
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
            continue
        raw_parts.append(content)
        try:
            proposals.append(_semantic_proposal(content))
        except ValueError as exc:
            errors.append(f"invalid_model_json: {exc}")
    base["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    base["prompt_chars"] = prompt_chars
    base["output_chars"] = sum(len(part) for part in raw_parts)
    base["raw_model_output"] = "\n\n".join(raw_parts) if raw_parts else None
    if proposals:
        merged = _merge_proposals(proposals)
        verified = verify_extraction(merged, blocks)
        llm_fields = apply_semantics(verified["fields"], blocks)
        base["rejected"] = verified["rejected"]
        base["llm_status"] = "completed" if not errors else "partial"
        base["error"] = "; ".join(errors) or None
    else:
        llm_fields = {name: None for name in FIELDS}
        base["llm_status"] = "failed"
        base["error"] = "; ".join(errors) or "invalid_model_json"
    base["fields"] = _merge_fields(apply_semantics(rules["fields"], blocks), llm_fields)
    base["status"] = "completed"
    return base


def _windows(blocks: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    if len(blocks) <= WINDOW:
        return [blocks]
    stride = WINDOW - OVERLAP
    windows = []
    start = 0
    while start < len(blocks):
        windows.append(blocks[start : start + WINDOW])
        if start + WINDOW >= len(blocks):
            break
        start += stride
    return windows


def _prompt(blocks: list[dict[str, Any]]) -> str:
    lines = []
    for block in blocks:
        text = str(block.get("text") or "").replace("\n", " ")
        lines.append(f"[{block.get('block_id')}] page {block.get('page')}: {text}")
    return "TEXT BLOCKS\n" + "\n".join(lines)


def _semantic_proposal(content: str) -> dict[str, Any]:
    text = content or ""
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        data = _parse_json(text) if '"fields"' in text or "fields" in text else None
        if data is None:
            raise ValueError("no JSON object") from None
    if isinstance(data, dict) and "fields" in data and "diagnosis" not in data:
        data = data["fields"]
    if not isinstance(data, dict):
        raise ValueError("missing diagnosis object")
    return {
        "fields": {
            "diagnosis": _as_candidates(data.get("diagnosis")),
            "specimen_site": _as_candidates(data.get("specimen_site")),
        }
    }


def _merge_proposals(proposals: list[dict[str, Any]]) -> dict[str, Any]:
    merged = {name: [] for name in ("diagnosis", "specimen_site")}
    for proposal in proposals:
        for name in merged:
            merged[name].extend((proposal.get("fields") or {}).get(name) or [])
    return {"fields": merged}


def _merge_fields(rule_fields: dict | None, llm_fields: dict | None) -> dict[str, Any]:
    output = {}
    for name in FIELDS:
        grouped: dict[str, list[dict[str, Any]]] = {}
        for origin, source in (("rule", rule_fields), ("llm", llm_fields)):
            for item in ((source or {}).get(name) or {}).get("candidates") or []:
                cloned = dict(item)
                cloned["origin"] = cloned.get("origin") or origin
                cloned["sources"] = list(cloned.get("sources") or [cloned["origin"]])
                grouped.setdefault(_key(cloned["value"]), []).append(cloned)
        candidates = []
        for group in grouped.values():
            kept = dict(group[0])
            kept["sources"] = sorted({source for item in group for source in item.get("sources") or []})
            ids = []
            for item in group:
                for block_id in item.get("block_ids") or []:
                    if block_id not in ids:
                        ids.append(block_id)
            kept["block_ids"] = ids
            statuses = {item.get("extraction_status") for item in group}
            if "evidence_checked" in statuses:
                kept["extraction_status"] = "evidence_checked"
                kept["semantic_reason"] = None
            elif "conflict" in statuses:
                kept["extraction_status"] = "conflict"
            else:
                kept["extraction_status"] = "needs_review"
                kept["semantic_reason"] = next(
                    (item.get("semantic_reason") for item in group if item.get("semantic_reason")),
                    None,
                )
            candidates.append(kept)
        from pathology_relay.extraction.semantic import SINGLE_VALUE_FIELDS, _incompatible

        confirmed = [item for item in candidates if item["extraction_status"] == "evidence_checked"]
        if name in SINGLE_VALUE_FIELDS and _incompatible(name, confirmed):
            for item in candidates:
                if item["extraction_status"] == "evidence_checked":
                    item["extraction_status"] = "conflict"
        output[name] = {"candidates": candidates} if candidates else None
    return output


def _key(value: str) -> str:
    return " ".join(str(value or "").split()).casefold()


def attach_structured_completion(client_cls: type[LLMClient] = LLMClient) -> None:
    """Register the schema call on the existing client without changing format=json behavior."""
    if getattr(client_cls, "complete_structured", None):
        return

    def complete_structured(self, system: str, user: str, schema: dict) -> str:
        if not self.configured:
            raise RuntimeError("llm_not_configured")
        if not self.is_local:
            raise RuntimeError("hybrid_refuses_remote_endpoint")
        import urllib.error
        import urllib.request

        url = "http://127.0.0.1:11434/api/chat"
        body = {
            "model": self.model,
            "stream": False,
            "format": schema,
            "think": False,
            "options": {"temperature": 0, "num_predict": 800},
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=600) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"http_{exc.code}: {detail}") from exc
        message = payload.get("message")
        if not isinstance(message, dict):
            raise RuntimeError("unexpected_chat_response")
        return _message_text(message)

    client_cls.complete_structured = complete_structured


attach_structured_completion()
