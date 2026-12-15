"""OpenAI-compatible field extraction. No key is read from source files."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from pathology_relay.extraction.verifier import verify_extraction
from pathology_relay.parser.pii import scan_text

logger = logging.getLogger(__name__)

PROMPT_VERSION = "1.1.1"
SYSTEM_PROMPT = """You extract pathology-report fields from numbered text blocks.
Return one JSON object and no other keys. Do not invent values, coordinates, pages, sheets, or clinical interpretations.
Copy text verbatim, including OCR errors. Do not silently correct spelling.
If a field is absent, use an empty list. Never return an empty string.
Never use a TCGA registry barcode as pathology_id, sample_id, block_id, or slide_id.
evidence_text must be an exact substring of the cited blocks.
Do not output bbox, sheet, cell_range, or confidence.
Keep every cassette or wax-block id, sample id, and laterality as its own candidate. Do not merge them.
Use only these keys inside fields: institution, pathology_id, sample_id, block_id, slide_id, report_date, specimen_site, diagnosis.
Each candidate object has value, evidence_text, and block_ids.
"""
RETRY_NOTE = (
    "\n\nReturn only a JSON object with the key fields. "
    "evidence_text must be copied from the block text itself, not from the bracket label. "
    "Keep OCR errors. Put each cassette id in its own block_id candidate. "
    "Use an empty list when the blocks do not state that field."
)


def extract_fields_from_parse(parse_result: dict[str, Any], *, client: Any | None = None) -> dict[str, Any]:
    blocks = parse_result.get("blocks") or []
    text = "\n".join(block.get("text") or "" for block in blocks)
    privacy = scan_text(text)
    llm = client if client is not None else LLMClient.from_env()
    base = {
        "method": "llm",
        "model": getattr(llm, "model", None),
        "base_url_host": getattr(llm, "host", None),
        "privacy": privacy,
        "fields": None,
        "rejected": [],
        "error": None,
        "prompt_version": PROMPT_VERSION,
        "elapsed_ms": None,
        "raw_model_output": None,
    }
    if not blocks:
        base["method"] = "not_run"
        base["status"] = "not_extracted"
        base["error"] = "no_text_blocks"
        return base
    if not privacy["external_transfer_allowed"]:
        base["method"] = "not_run"
        base["status"] = "blocked_privacy"
        base["error"] = "direct_identifier_found"
        logger.error("field extraction stopped: parsed text has %s direct-identifier hit(s)", privacy["finding_count"])
        return base
    if not llm.configured:
        base["status"] = "llm_unavailable"
        base["method"] = "not_run"
        base["model"] = None
        base["error"] = "llm_not_configured"
        logger.error("field extraction not run: no LLM API configuration")
        return base
    prompt = _prompt(blocks)
    started = time.perf_counter()
    result = _complete_once(llm, prompt, blocks)
    if result.get("status") != "completed" or not _has_accepted_value(result.get("fields")):
        focused = _focused_blocks(blocks)
        result = _complete_once(llm, _prompt(focused) + RETRY_NOTE, blocks)
    base["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    base.update(result)
    return base


def _complete_once(llm: Any, prompt: str, blocks: list[dict[str, Any]]) -> dict[str, Any]:
    try:
        content = llm.complete(SYSTEM_PROMPT, prompt)
    except Exception as exc:
        logger.exception("LLM request failed")
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}", "raw_model_output": None}
    try:
        proposal = _parse_json(content)
    except ValueError as exc:
        return {
            "status": "failed",
            "error": f"invalid_model_json: {exc}",
            "raw_model_output": content,
        }
    verified = verify_extraction(_normalize_proposal(proposal), blocks)
    return {
        "status": "completed",
        "fields": verified["fields"],
        "rejected": verified["rejected"],
        "error": None,
        "raw_model_output": content,
    }


def _normalize_proposal(proposal: dict[str, Any]) -> dict[str, Any]:
    """Map the shapes Qwen actually returns onto the candidate schema. Values are not invented."""
    fields = proposal.get("fields")
    if isinstance(fields, list):
        merged: dict[str, Any] = {}
        for item in fields:
            if not isinstance(item, dict):
                continue
            for key, value in item.items():
                merged.setdefault(key, [])
                merged[key] = _as_candidates(merged[key]) + _as_candidates(value)
        fields = merged
    if not isinstance(fields, dict):
        return {"fields": {}}
    return {"fields": {key: _as_candidates(value) for key, value in fields.items()}}


def _as_candidates(value: Any) -> list[dict[str, Any]]:
    if value in (None, "", [], {}):
        return []
    if isinstance(value, list):
        items: list[dict[str, Any]] = []
        for entry in value:
            items.extend(_as_candidates(entry))
        return items
    if isinstance(value, dict):
        text = str(value.get("value") or "").strip()
        if text.lower() in {"", "unknown", "null", "none", "n/a"}:
            return []
        evidence = str(value.get("evidence_text") or text).strip()
        return [{"value": text, "evidence_text": evidence, "block_ids": value.get("block_ids") or []}]
    text = str(value).strip()
    if text.lower() in {"unknown", "null", "none", "n/a"}:
        return []
    return [{"value": text, "evidence_text": text, "block_ids": []}]


def _focused_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    keys = (
        "diagnosis",
        "carcinoma",
        "cassette",
        "specimen",
        "pathology",
        "breast",
        "slide",
        "block",
        "date",
        "病理",
        "蜡块",
        "样本",
        "切片",
        "诊断",
        "取材",
        "医院",
        "日期",
    )
    picked: set[int] = set()
    for index, block in enumerate(blocks):
        text = (block.get("text") or "").lower()
        if any(key in text for key in keys):
            for offset in range(0, 3):
                if index + offset < len(blocks):
                    picked.add(index + offset)
    if not picked:
        return blocks[:40]
    return [blocks[index] for index in sorted(picked)[:80]]


def _has_accepted_value(fields: dict | None) -> bool:
    for value in (fields or {}).values():
        if value and value.get("candidates"):
            return True
    return False


def _prompt(blocks: list[dict[str, Any]]) -> str:
    lines = []
    for block in blocks:
        text = (block.get("text") or "").replace("\n", " ")
        page = block.get("page")
        locator = f"page {page}" if page else f"sheet {block.get('sheet')} cell {block.get('cell_range')}"
        lines.append(f"[{block['block_id']}] {locator}: {text}")
    return "TEXT BLOCKS\n" + "\n".join(lines)


def _parse_json(content: str) -> dict[str, Any]:
    text = content or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"^.*?</think>", "", text, flags=re.S).strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            raise ValueError("no JSON object") from None
        data = json.loads(match.group(0))
    if not isinstance(data, dict) or "fields" not in data:
        raise ValueError("missing fields object")
    return data


class LLMClient:
    def __init__(self, base_url: str | None, api_key: str | None, model: str | None) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or ""
        self.is_local = _is_local(self.base_url)

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    @property
    def host(self) -> str | None:
        if not self.base_url:
            return None
        return re.sub(r"^https?://", "", self.base_url).split("/")[0]

    @classmethod
    def from_env(cls) -> "LLMClient":
        _load_dotenv()
        base = os.environ.get("LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
        key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
        model = os.environ.get("LLM_MODEL") or os.environ.get("OPENAI_MODEL")
        if not key and not base and not model:
            discovered = _discover_local_ollama()
            if discovered:
                base, key, model = discovered
        return cls(base, key, model)

    def complete(self, system: str, user: str) -> str:
        if not self.configured:
            raise RuntimeError("llm_not_configured")
        timeout = 600 if self.is_local else 120
        try:
            return self._post_chat(system, user, timeout=timeout, disable_think=self.is_local)
        except RuntimeError as exc:
            if self.is_local and str(exc).startswith("http_400"):
                return self._post_chat(system, user, timeout=timeout, disable_think=False)
            raise

    def _post_chat(self, system: str, user: str, *, timeout: int, disable_think: bool) -> str:
        if self.is_local:
            return self._post_ollama(system, user, timeout=timeout, disable_think=disable_think)
        url = self.base_url + "/chat/completions"
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"http_{exc.code}: {detail}") from exc
        try:
            message = payload["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("unexpected_chat_response") from exc
        return _message_text(message)

    def _post_ollama(self, system: str, user: str, *, timeout: int, disable_think: bool) -> str:
        url = "http://127.0.0.1:11434/api/chat"
        body = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "think": False if disable_think else True,
            "options": {"temperature": 0, "num_predict": 1200},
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
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"http_{exc.code}: {detail}") from exc
        message = payload.get("message")
        if not isinstance(message, dict):
            raise RuntimeError("unexpected_chat_response")
        return _message_text(message)


def _message_text(message: dict) -> str:
    content = message.get("content") or ""
    if not str(content).strip():
        content = message.get("reasoning") or message.get("thinking") or ""
    return str(content)


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(override=False)


def _is_local(url: str) -> bool:
    host = re.sub(r"^https?://", "", url or "").split("/")[0].split(":")[0]
    return host in {"127.0.0.1", "localhost"}


def _discover_local_ollama() -> tuple[str, str, str] | None:
    request = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    models = payload.get("models") or []
    if not models:
        return None
    name = models[0].get("name")
    if not name:
        return None
    logger.info("using local Ollama model %s", name)
    return "http://127.0.0.1:11434/v1", "ollama", name
