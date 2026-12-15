import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4
from zipfile import BadZipFile, ZipFile

from fastapi import HTTPException, UploadFile, status

max_file_bytes = 32 * 1024 * 1024
chunk_size = 1024 * 1024
backend_dir = Path(__file__).resolve().parents[1]
media_types = {
    ".pdf": "application/pdf",
    ".csv": "text/csv",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


@dataclass(frozen=True)
class StoredDocument:
    id: UUID
    filename: str
    media_type: str
    size_bytes: int
    sha256: str


def document_path(version_id: UUID) -> Path:
    directory = Path(os.getenv("PATHOLOGY_CASE_DOCUMENT_DIR") or ".local-case-documents")
    return backend_dir / directory / version_id.hex


def matches_format(path: Path, extension: str) -> bool:
    with path.open("rb") as source:
        signature = source.read(16)
    if extension == ".pdf":
        return signature.startswith(b"%PDF-")
    if extension in (".jpg", ".jpeg"):
        return signature.startswith(b"\xff\xd8\xff")
    if extension == ".png":
        return signature.startswith(b"\x89PNG\r\n\x1a\n")
    if extension == ".xlsx":
        try:
            with ZipFile(path) as workbook:
                return {"[Content_Types].xml", "xl/workbook.xml"} <= set(workbook.namelist())
        except BadZipFile:
            return False
    try:
        with path.open(encoding="utf-8-sig") as source:
            for chunk in iter(lambda: source.read(chunk_size), ""):
                if any(character not in "\r\n\t" and ord(character) < 32 for character in chunk):
                    return False
    except UnicodeDecodeError:
        return False
    return True


def store_upload(upload: UploadFile) -> StoredDocument:
    raw_name = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    filename = "".join(character for character in raw_name if character.isprintable()).strip()
    extension = Path(filename).suffix.lower()
    if extension not in media_types or len(filename) > 200:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "请选择受支持的文件，文件名最多 200 个字符")
    if upload.size is not None and upload.size > max_file_bytes:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "单个文件最大 32 MiB")

    version_id = uuid4()
    path = document_path(version_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    output = path.open("xb")
    try:
        with output:
            for chunk in iter(lambda: upload.file.read(chunk_size), b""):
                size += len(chunk)
                if size > max_file_bytes:
                    raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "单个文件最大 32 MiB")
                output.write(chunk)
                digest.update(chunk)
            output.flush()
            os.fsync(output.fileno())
        if size == 0 or not matches_format(path, extension):
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "文件为空或内容与文件格式不匹配")
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return StoredDocument(version_id, filename, media_types[extension], size, digest.hexdigest())
