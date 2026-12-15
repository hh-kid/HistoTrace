"""Excel evidence. A cell is one block; coordinates are the sheet and cell address."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pathology_kg.model import header_key


CONTEXT_MARKERS = ("paraffin", "frozen", "石蜡", "冰冻", "组织处理")


def _is_structural_context(text: str) -> bool:
    normalized = text.casefold()
    return any(marker in normalized for marker in CONTEXT_MARKERS)


def parse_workbook(path: str | Path) -> dict[str, Any]:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    path = Path(path)
    source = path.open("rb")
    try:
        workbook = load_workbook(source, data_only=True, read_only=True)
    except BaseException:
        source.close()
        raise
    try:
        pages = []
        blocks = []
        for sheet_index, sheet in enumerate(workbook.worksheets):
            column_context: dict[int, list[dict[str, str]]] = {}
            pages.append(
                {
                    "page": None,
                    "width": None,
                    "height": None,
                    "rotation": None,
                    "parser": "native_xlsx",
                    "failure_reason": None,
                    "native_character_count": None,
                    "image_area_ratio": None,
                    "sheet": sheet.title,
                }
            )
            for row in sheet.iter_rows():
                for cell in row:
                    if cell.value is None:
                        continue
                    text = str(cell.value).strip()
                    if not text:
                        continue
                    address = f"{get_column_letter(cell.column)}{cell.row}"
                    context = column_context.get(cell.column, [])
                    if header_key(text) == "block#" and context:
                        context_text = " / ".join(item["text"] for item in context)
                        context_evidence = [dict(item) for item in context]
                    else:
                        context_text = ""
                        context_evidence = []
                    blocks.append(
                        {
                            "block_id": f"s{sheet_index}-r{cell.row:04d}c{cell.column:04d}",
                            "page": None,
                            "text": text,
                            "bbox": None,
                            "source": "native_xlsx",
                            "confidence": None,
                            "sheet": sheet.title,
                            "cell_range": address,
                            **({"context": context_text, "context_evidence": context_evidence} if context_text else {}),
                        }
                    )
                    if _is_structural_context(text):
                        entries = column_context.setdefault(cell.column, [])
                        entries.append({"sheet": sheet.title, "cell_range": address, "text": text})
                        del entries[:-3]
        return {
            "source_name": path.name,
            "asset_type": "xlsx",
            "page_count": 0,
            "pages": pages,
            "blocks": blocks,
        }
    finally:
        workbook.close()
        source.close()
