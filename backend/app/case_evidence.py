from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.cases import non_null_text
from app.document_content import csv_media_type, pdf_media_type, read_csv_rows, read_pdf_page, read_xlsx_rows, xlsx_media_type


class FileLocator(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["file"]


class PageLocator(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["pdf_page"]
    page: Annotated[int, Field(ge=1)]


class RowLocator(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["table_row"]
    row: Annotated[int, Field(ge=1, le=100_000)]
    sheet: Annotated[str, StringConstraints(min_length=1, max_length=255, pattern=non_null_text)] | None = None


Locator = Annotated[FileLocator | PageLocator | RowLocator, Field(discriminator="kind")]


class EvidenceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: UUID
    version: Annotated[int, Field(ge=1, le=2_147_483_647)]
    locator: Locator


def validate_locator(locator: Locator, media_type: str, path: Path) -> None:
    if isinstance(locator, PageLocator):
        if media_type != pdf_media_type:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "页码只适用于 PDF")
        read_pdf_page(path, locator.page)
    elif isinstance(locator, RowLocator):
        if media_type == csv_media_type and locator.sheet is None:
            rows = read_csv_rows(path, locator.row, 1)
        elif media_type == xlsx_media_type and locator.sheet is not None:
            rows = read_xlsx_rows(path, locator.sheet, locator.row, 1)
        else:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "CSV 只需行号，XLSX 须指定工作表和行号")
        if not rows.rows:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "指定表格行不存在")
