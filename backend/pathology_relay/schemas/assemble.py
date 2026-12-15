"""Build the backend JSON document."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"


def _extraction_record(extraction: dict[str, Any]) -> dict[str, Any]:
    record = {
        "method": extraction.get("method"),
        "status": extraction.get("status"),
        "model": extraction.get("model"),
        "base_url_host": extraction.get("base_url_host"),
        "error": extraction.get("error"),
        "privacy": extraction.get("privacy") or {},
        "rejected": extraction.get("rejected") or [],
    }
    for key in (
        "prompt_version",
        "elapsed_ms",
        "raw_model_output",
        "llm_status",
        "mode",
        "chunk_count",
        "prompt_chars",
        "output_chars",
        "rule_notes",
    ):
        if key in extraction:
            record[key] = extraction.get(key)
    return record


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def assemble_asset(
    pdf_path: Path,
    parse_result: dict[str, Any],
    extraction: dict[str, Any],
    links: dict[str, Any],
    *,
    gdc_file_id: str | None = None,
    gdc_case_submitter_id: str | None = None,
    gdc_md5: str | None = None,
    schema_version: str = SCHEMA_VERSION,
) -> dict[str, Any]:
    pdf_path = Path(pdf_path)
    asset = {
        "filename": pdf_path.name,
        "sha256": file_sha256(pdf_path),
        "byte_size": pdf_path.stat().st_size,
        "page_count": parse_result.get("page_count") or len(parse_result.get("pages") or []),
        "gdc_file_id": gdc_file_id,
        "gdc_case_submitter_id": gdc_case_submitter_id,
        "gdc_md5": gdc_md5,
    }
    if schema_version == "1.1.0":
        asset["asset_type"] = parse_result.get("asset_type")
    return {
        "schema_version": schema_version,
        "asset": asset,
        "pages": parse_result.get("pages") or [],
        "blocks": parse_result.get("blocks") or [],
        "field_extraction": _extraction_record(extraction),
        "fields": extraction.get("fields"),
        "links": links,
    }
