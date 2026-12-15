import csv
from datetime import date, datetime, time
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from fastapi import HTTPException, status
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel
from pypdf import PdfReader
from pypdf.errors import PyPdfError

pdf_media_type = "application/pdf"
csv_media_type = "text/csv"
xlsx_media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
max_pdf_characters = 50_000
max_workbook_bytes = 64 * 1024 * 1024
max_columns = 100
max_cell_characters = 2_000


class PdfPage(BaseModel):
    page: int
    page_count: int
    text: str
    has_text: bool
    truncated: bool


class TableRow(BaseModel):
    row: int
    line_start: int | None = None
    line_end: int | None = None
    cells: list[str | None]


class TableWindow(BaseModel):
    sheet: str | None = None
    sheet_names: list[str] | None = None
    rows: list[TableRow]
    column_limit: int = max_columns
    cell_character_limit: int = max_cell_characters


def read_pdf_page(path: Path, page: int) -> PdfPage:
    try:
        with path.open("rb") as source:
            pdf = PdfReader(source)
            if pdf.is_encrypted:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "加密 PDF 请先解密后再上传")
            page_count = len(pdf.pages)
            if page > page_count:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "PDF 页码不存在")
            content = (pdf.pages[page - 1].extract_text() or "").strip()
    except (PyPdfError, ValueError, KeyError, TypeError, IndexError, RecursionError, OSError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "无法读取 PDF 内容") from None
    return PdfPage(
        page=page, page_count=page_count, has_text=bool(content),
        text=content[:max_pdf_characters], truncated=len(content) > max_pdf_characters,
    )


def read_csv_rows(path: Path, start: int, limit: int) -> TableWindow:
    rows = []
    try:
        with path.open(encoding="utf-8-sig", newline="") as source:
            reader = csv.reader(source, strict=True)
            last_line = 0
            for number, cells in enumerate(reader, start=1):
                first_line = last_line + 1
                last_line = reader.line_num
                if start <= number:
                    rows.append(TableRow(
                        row=number, line_start=first_line, line_end=last_line,
                        cells=[cell[:max_cell_characters] for cell in cells[:max_columns]],
                    ))
                    if len(rows) == limit:
                        break
    except (csv.Error, UnicodeError, OSError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "无法读取 CSV 内容") from None
    return TableWindow(rows=rows)


def cell_text(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    return str(value)[:max_cell_characters]


def read_xlsx_rows(path: Path, sheet: str | None, start: int, limit: int) -> TableWindow:
    try:
        with ZipFile(path) as archive:
            if sum(member.file_size for member in archive.infolist()) > max_workbook_bytes:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Excel 文件解压后体积过大")
        with path.open("rb") as source:
            workbook = load_workbook(source, read_only=True, data_only=True, keep_links=False)
            try:
                names = [worksheet.title for worksheet in workbook.worksheets]
                if not names:
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Excel 文件没有可读工作表")
                selected = sheet if sheet is not None else names[0]
                if selected not in names:
                    raise HTTPException(status.HTTP_404_NOT_FOUND, "工作表不存在")
                worksheet = workbook[selected]
                values = worksheet.iter_rows(
                    min_row=start, max_row=start + limit - 1, max_col=max_columns, values_only=True,
                )
                rows = []
                for number, cells in enumerate(values, start=start):
                    populated_cells = [cell_text(value) for value in cells]
                    while populated_cells and populated_cells[-1] is None:
                        populated_cells.pop()
                    rows.append(TableRow(row=number, cells=populated_cells))
                return TableWindow(sheet=selected, sheet_names=names, rows=rows)
            finally:
                workbook.close()
    except (BadZipFile, InvalidFileException, DefusedXmlException, ParseError,
            ValueError, KeyError, TypeError, IndexError, OSError):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "无法读取 Excel 内容") from None
