"""Run the team's Phase 1.2 parser in a separate process."""

import json
import logging
import sys
from pathlib import Path

from pathology_kg.handover import ReviewedMapping, capture_handover_rows, load_reviewed_mapping
from pathology_relay import extract_fields, parse_asset
from pathology_relay.extraction.extractor import LLMClient


def analyze(path: str, extension: str, language: str, model: str, handover_aliases: dict | None = None) -> dict:
    parsed = parse_asset(path, format_hint=extension, ocr_lang=language)
    client = LLMClient("http://127.0.0.1:11434/v1", "ollama", model)
    extraction = extract_fields(parsed, client=client, mode="hybrid")
    pages = [
        {
            "page": page.get("page"),
            "sheet": page.get("sheet"),
            "parser": page["parser"],
        }
        for page in parsed["pages"]
    ]
    state = extraction["status"]
    if any(page["parser"] == "failed" for page in pages):
        state = "partial" if parsed["blocks"] else "unreadable"
    result = {
        "pipeline_version": "1.2.2",
        "language": language,
        "status": state,
        "page_count": parsed["page_count"],
        "pages": pages,
        "block_count": len(parsed["blocks"]),
        "model": model if extraction["llm_status"] in {"completed", "partial", "failed"} else None,
        "llm_status": extraction["llm_status"],
        "fields": extraction["fields"],
    }
    if extension == ".xlsx" and state == "completed":
        mapping = load_reviewed_mapping() if handover_aliases is None else ReviewedMapping(aliases=handover_aliases)
        result["kg_handover_rows"] = capture_handover_rows(parsed["blocks"], mapping)
    return result


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    job = json.loads(sys.stdin.buffer.read())
    # Paddle can emit native logs on stdout even when Python logging is disabled.
    result = analyze(**job)
    Path(sys.argv[1]).write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
