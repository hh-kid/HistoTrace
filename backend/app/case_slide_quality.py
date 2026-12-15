"""Inspect a stored tissue patch and serve its version-bound QC evidence."""

import json
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.authentication import AuthenticatedAccount, DatabaseSession
from app.case_documents import VersionNumber, readable_version
from app.models import CaseDocument
from pathology_relay.slides.config import QualityConfig


router = APIRouter(prefix="/api/v1/cases/{case_id}/documents/{document_id}/versions/{version}/slide-quality",
                   tags=["切片图像质检"])
config = QualityConfig.from_json(
    Path(__file__).resolve().parents[1] / "pathology_relay" / "slides" / "quality_parameters.json"
)
inspection_slot = BoundedSemaphore()
private_headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
Artifact = Literal["overlay", "focus_score_map", "tissue_mask", "checked_mask", "suspected_defocus_mask"]
Scale = Literal["unknown", "original", "downsampled"]


def quality_input(db, case_id, document_id, version, account, scale):
    record, original = readable_version(db, case_id, document_id, version, account)
    kind = db.scalar(select(CaseDocument.document_type).where(CaseDocument.id == document_id))
    if kind != "slide_image" or record.media_type not in {"image/png", "image/jpeg"}:
        raise HTTPException(415, "请选择已归档为切片图像的 PNG 或 JPG 组织局部图")
    try:
        from pathology_relay.slides.quality import ALGORITHM_VERSION, FileVersion
    except ImportError:
        raise HTTPException(503, "切片质检运行依赖不可用") from None
    binding = FileVersion(record.document_id, record.id, record.version, record.sha256)
    identity = f"{record.id}:{record.sha256}:{ALGORITHM_VERSION}:{config.fingerprint}:{scale}"
    directory = original.parent / ".slide-quality" / sha256(identity.encode("ascii")).hexdigest()
    return binding, original, directory


def read_quality(directory, binding, scale):
    try:
        result = json.loads((directory / "result.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise HTTPException(503, "质检结果暂时无法读取") from None
    if (not isinstance(result, dict) or result.get("file_version") != {
        "document_id": str(binding.document_id), "version_id": str(binding.version_id),
        "version": binding.version, "expected_sha256": binding.expected_sha256,
    } or result.get("parameter_sha256") != config.fingerprint
            or result.get("source_downsample") != (1.0 if scale == "original" else None)
            or result.get("source_is_downsampled", False) != (scale == "downsampled")):
        raise HTTPException(503, "已保存质检结果与所选资料版本不匹配")
    return result


@router.post("", summary="对已归档的切片组织局部图执行质检")
def inspect_quality(
    case_id: UUID, document_id: UUID, version: VersionNumber, account: AuthenticatedAccount,
    db: DatabaseSession, response: Response, scale: Scale = "unknown",
) -> dict:
    binding, original, directory = quality_input(db, case_id, document_id, version, account, scale)
    result = read_quality(directory, binding, scale)
    if result is None:
        from pathology_relay.slides.quality import inspect_patch

        db.rollback()
        if not inspection_slot.acquire(blocking=False):
            raise HTTPException(429, "正在质检另一张切片，请稍后重试", headers={"Retry-After": "2"})
        try:
            result = inspect_patch(original, config, output_dir=directory, file_version=binding,
                                   source_downsample=1.0 if scale == "original" else None,
                                   source_is_downsampled=scale == "downsampled", save_read_errors=False)
        except FileExistsError:
            result = read_quality(directory, binding, scale)
            if result is None:
                raise HTTPException(503, "质检结果暂时无法读取") from None
        except OSError:
            raise HTTPException(503, "暂时无法保存质检结果") from None
        finally:
            inspection_slot.release()
        readable_version(db, case_id, document_id, version, account)
    response.headers.update(private_headers)
    return {**result, "source_scale": scale}


@router.get("", summary="查询指定版本的切片质检结果")
def get_quality(
    case_id: UUID, document_id: UUID, version: VersionNumber, account: AuthenticatedAccount,
    db: DatabaseSession, response: Response, scale: Scale = "unknown",
) -> dict:
    binding, _, directory = quality_input(db, case_id, document_id, version, account, scale)
    result = read_quality(directory, binding, scale)
    if result is None:
        raise HTTPException(404, "该版本尚未执行质检")
    response.headers.update(private_headers)
    return {**result, "source_scale": scale}


@router.get("/artifacts/{artifact}", response_class=FileResponse, summary="读取指定版本的质检图")
def get_quality_artifact(
    case_id: UUID, document_id: UUID, version: VersionNumber, artifact: Artifact,
    account: AuthenticatedAccount, db: DatabaseSession, scale: Scale = "unknown",
) -> FileResponse:
    binding, _, directory = quality_input(db, case_id, document_id, version, account, scale)
    result = read_quality(directory, binding, scale)
    filename = f"{artifact}.png"
    if result is None or result["artifacts"].get(artifact) != filename or not (directory / filename).is_file():
        raise HTTPException(404, "该版本没有此质检图")
    return FileResponse(directory / filename, media_type="image/png", headers=private_headers)
