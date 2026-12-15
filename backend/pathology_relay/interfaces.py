"""Stable entry points for a later REST or MCP wrapper."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def parse_asset(
    path: str | Path,
    *,
    ocr: bool = True,
    ocr_engine: Any | None = None,
    ocr_lang: str = "en",
    format_hint: str | None = None,
) -> dict[str, Any]:
    """Read one PDF, Excel workbook, or label image."""
    path = Path(path)
    suffix = (format_hint or path.suffix).lower()
    if suffix in {".xlsx", ".xlsm"}:
        from pathology_relay.parser.table_parser import parse_workbook

        return parse_workbook(path)
    if suffix in {".png", ".jpg", ".jpeg"}:
        from pathology_relay.parser.image_parser import parse_image

        return parse_image(path, ocr=ocr, ocr_engine=ocr_engine, ocr_lang=ocr_lang or "ch")
    from pathology_relay.parser.pdf_parser import parse_pdf

    return parse_pdf(path, ocr=ocr, ocr_engine=ocr_engine, ocr_lang=ocr_lang)


def extract_fields(
    parse_result: dict[str, Any],
    *,
    client: Any | None = None,
    mode: str = "llm",
) -> dict[str, Any]:
    """Extract fields. mode='llm' keeps the Phase 1.1 path. mode='hybrid' adds rules."""
    if mode == "hybrid":
        from pathology_relay.extraction.hybrid import extract_hybrid

        return extract_hybrid(parse_result, client=client)
    if mode != "llm":
        raise ValueError(f"unknown extraction mode: {mode}")
    from pathology_relay.extraction.extractor import extract_fields_from_parse

    return extract_fields_from_parse(parse_result, client=client)


def find_links(report_file_id: str, metadata_dir: str | Path) -> dict[str, Any]:
    """Return GDC relationships that were actually present in saved metadata."""
    from pathology_relay.linkage.linker import find_links as _find_links

    return _find_links(report_file_id, metadata_dir)
