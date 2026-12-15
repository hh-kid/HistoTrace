"""Independent PNG/JPEG tissue and focus inspection for pathology patches."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
from shutil import rmtree
from time import perf_counter
from uuid import UUID, uuid4

import cv2
import numpy as np
from PIL import Image

from .config import QualityConfig
from .focus import FocusResult, detect_focus, merged_focus_regions
from .image_integrity import PNG_SIGNATURE, jpeg_has_complete_scan, png_integrity_error
from .tissue import segment_tissue
from .visualization import mark_regions, score_image, write_png


ALGORITHM_VERSION = "1.0.1"
SCHEMA_VERSION = "1.0.0"


@dataclass(frozen=True)
class FileVersion:
    document_id: UUID
    version_id: UUID
    version: int
    expected_sha256: str

    def __post_init__(self) -> None:
        if type(self.version) is not int or self.version < 1:
            raise ValueError("version must be a positive integer")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", self.expected_sha256):
            raise ValueError("expected_sha256 must contain 64 hexadecimal digits")


def _read_pixels(data: bytes, max_pixels: int) -> tuple[np.ndarray | None, str | None]:
    if data.startswith(PNG_SIGNATURE):
        error = png_integrity_error(data, max_pixels)
        if error is not None:
            return None, error
    elif data.startswith(b"\xff\xd8\xff"):
        if not jpeg_has_complete_scan(data):
            return None, "image_decode_error"
    else:
        return None, "unsupported_or_invalid_signature"
    try:
        with Image.open(BytesIO(data), formats=("PNG", "JPEG")) as image:
            if image.width * image.height > max_pixels:
                return None, "decoded_pixel_limit"
            image.load()
            if "A" in image.getbands() or "transparency" in image.info:
                rgba = image.convert("RGBA")
                image = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
            if image.mode.startswith("I;16"):
                grey = ((np.asarray(image).astype(np.uint32) + 128) // 257).astype(np.uint8)
                return cv2.cvtColor(grey, cv2.COLOR_GRAY2BGR), None
            return cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR), None
    except Image.DecompressionBombError:
        return None, "decoded_pixel_limit"
    except (OSError, SyntaxError, ValueError):
        return None, "image_decode_error"


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _finding(status: str, reason: str, recommendation: str) -> dict:
    return {"status": status, "reason": reason, "recommendation": recommendation}


def _analyze(
    bgr: np.ndarray, config: QualityConfig, source_downsample: float | None, result: dict,
    *, source_is_downsampled: bool = False,
) -> tuple[np.ndarray, FocusResult]:
    height, width = bgr.shape[:2]
    full_pixels = width * height
    tissue = segment_tissue(bgr, config.tissue)
    tissue_pixels = int(tissue.mask.sum())
    tissue_fraction = tissue_pixels / full_pixels
    findings = []
    skip_focus = False
    if source_is_downsampled or (source_downsample is not None and source_downsample > 1):
        findings.append(_finding("insufficient_resolution", "source_downsampled", "请提供同一位置的原始分辨率局部图。"))
        skip_focus = True
    elif min(width, height) < config.min_image_side_px:
        findings.append(_finding("insufficient_resolution", "short_side_below_minimum", "请提供原始分辨率且尺寸足够的局部图。"))
        skip_focus = True

    if tissue_fraction <= config.blank_max_tissue_fraction:
        findings.append(_finding("suspected_blank", "tissue_fraction_at_or_below_blank_limit", "请核对取图位置，必要时补传含组织的局部图。"))
        skip_focus = True
    elif tissue_fraction < config.coverage_min_tissue_fraction:
        findings.append(_finding("insufficient_tissue_coverage", "tissue_fraction_below_coverage_limit", "请核对取图范围及小块组织是否完整。"))

    if skip_focus:
        focus = FocusResult(np.zeros_like(tissue.mask), np.zeros_like(tissue.mask), [])
    else:
        focus = detect_focus(bgr, tissue.mask, config.focus)
    checked_pixels = int(focus.checked_mask.sum())
    checked_fraction = _ratio(checked_pixels, tissue_pixels)
    sufficient = (
        not skip_focus and checked_pixels >= config.focus.min_checked_px
        and checked_fraction is not None and checked_fraction >= config.focus.min_checked_tissue_fraction
    )
    if not skip_focus and not sufficient:
        reason = "checked_pixels_below_minimum" if checked_pixels < config.focus.min_checked_px else "checked_fraction_below_minimum"
        findings.append(_finding("insufficient_effective_tissue", reason, "可判定的组织不足，请核对原图或补传组织更完整的局部图。"))
    if not sufficient:
        focus.suspected_mask.fill(False)
    suspected_pixels = int(focus.suspected_mask.sum())
    regions = merged_focus_regions(focus.suspected_mask, config.focus.merge_gap_px)
    for region in regions:
        region.update(type="suspected_defocus", fraction_of_checked_tissue=region["pixels"] / checked_pixels)
    if regions:
        findings.append(_finding("suspected_defocus", "low_focus_scores_on_tissue", "请放大核对标记区域，必要时补传同位置的清晰图像。"))
    if not findings:
        findings.append(_finding("ok", "no_flag_at_configured_thresholds", "可核对组织覆盖范围和原图。"))

    result.update(
        findings[0],
        width=width,
        height=height,
        total_pixels=full_pixels,
        tissue_pixels=tissue_pixels,
        checked_tissue_pixels=checked_pixels,
        suspected_defocus_tissue_pixels=suspected_pixels,
        tissue_fraction=tissue_fraction,
        checked_tissue_fraction=checked_fraction,
        suspected_defocus_fraction=_ratio(suspected_pixels, checked_pixels) if sufficient else None,
        focus_evidence_sufficient=sufficient,
        findings=findings,
        tissue_regions=tissue.regions,
        problem_regions=regions,
        tiles=focus.tiles,
    )
    return tissue.mask, focus


def _publish(
    destination: Path, result: dict, bgr: np.ndarray | None,
    masks: tuple[np.ndarray, FocusResult] | None, config: QualityConfig,
) -> None:
    destination = destination.absolute()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Inspection output already exists: {destination}")
    # Inherit the destination permissions. The sibling directory can be published by rename.
    staging = destination.parent / f".slide-quality-{uuid4().hex}"
    staging.mkdir()
    try:
        if bgr is not None and masks is not None:
            tissue, focus = masks
            for key, mask in {
                "tissue_mask": tissue, "checked_mask": focus.checked_mask, "suspected_defocus_mask": focus.suspected_mask,
            }.items():
                name = f"{key}.png"
                write_png(staging / name, mask.astype(np.uint8) * 255)
                result["artifacts"][key] = name
            write_png(staging / "overlay.png", mark_regions(bgr, tissue, focus.suspected_mask, result["problem_regions"]))
            write_png(staging / "focus_score_map.png", score_image(focus.checked_mask, focus.tiles, config.focus))
            result["artifacts"].update(overlay="overlay.png", focus_score_map="focus_score_map.png")
        (staging / "result.json").write_text(
            json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8",
        )
        staging.rename(destination)
    finally:
        if staging.exists():
            rmtree(staging)


def inspect_patch(
    image_path: str | Path,
    config: QualityConfig | None = None,
    *,
    output_dir: str | Path | None = None,
    file_version: FileVersion | None = None,
    source_downsample: float | None = None,
    source_is_downsampled: bool = False,
    save_read_errors: bool = True,
) -> dict:
    """Inspect encoded PNG/JPEG bytes. Optionally publish a new, immutable result directory."""
    if source_downsample is not None and (not math.isfinite(source_downsample) or source_downsample < 1):
        raise ValueError("source_downsample must be finite and at least 1")
    config = config if config is not None else QualityConfig()
    path = Path(image_path)
    result = dict(
        schema_version=SCHEMA_VERSION,
        algorithm_version=ALGORITHM_VERSION,
        parameter_version=config.parameter_version,
        parameter_sha256=config.fingerprint,
        focus_metric=config.focus.metric,
        focus_threshold=config.focus.threshold,
        source_downsample=source_downsample,
        image_sha256=None,
        file_version={
            "document_id": str(file_version.document_id), "version_id": str(file_version.version_id),
            "version": file_version.version, "expected_sha256": file_version.expected_sha256.lower(),
        } if file_version else None,
        width=None, height=None, total_pixels=None, tissue_pixels=None, checked_tissue_pixels=None,
        suspected_defocus_tissue_pixels=None, tissue_fraction=None, checked_tissue_fraction=None,
        suspected_defocus_fraction=None, focus_evidence_sufficient=False,
        findings=[], tissue_regions=[], problem_regions=[], tiles=[], artifacts={},
        decode_ms=None, inference_ms=None,
    )
    if source_is_downsampled:
        result["source_is_downsampled"] = True
    began = perf_counter()
    bgr = None
    error = None
    try:
        with path.open("rb") as file:
            data = file.read(config.max_file_bytes + 1)
    except OSError:
        error = "file_io_error"
    else:
        if len(data) > config.max_file_bytes:
            error = "encoded_size_limit"
        else:
            result["image_sha256"] = sha256(data).hexdigest()
            if file_version and result["image_sha256"] != result["file_version"]["expected_sha256"]:
                error = "sha256_mismatch"
            else:
                bgr, error = _read_pixels(data, config.max_image_pixels)
    result["decode_ms"] = round((perf_counter() - began) * 1000, 3)

    masks = None
    if error:
        if error == "sha256_mismatch":
            finding = _finding("version_mismatch", error, "请按文件版本重新读取并核对 SHA-256。")
        else:
            finding = _finding("read_failed", error, "请检查文件完整性、格式及大小，必要时重新上传 PNG 或 JPG。")
        result.update(finding, findings=[finding])
    else:
        began = perf_counter()
        masks = _analyze(bgr, config, source_downsample, result, source_is_downsampled=source_is_downsampled)
        result["inference_ms"] = round((perf_counter() - began) * 1000, 3)
    if output_dir is not None and (save_read_errors or error not in {"file_io_error", "sha256_mismatch"}):
        _publish(Path(output_dir), result, bgr, masks, config)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="Directory that does not exist yet")
    parser.add_argument("--config", type=Path, help="JSON parameter file")
    parser.add_argument("--source-downsample", type=float)
    parser.add_argument("--document-id", type=UUID)
    parser.add_argument("--version-id", type=UUID)
    parser.add_argument("--file-version", type=int)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args()
    version_fields = (args.document_id, args.version_id, args.file_version, args.expected_sha256)
    if any(value is not None for value in version_fields) and None in version_fields:
        parser.error("File version binding requires --document-id, --version-id, --file-version and --expected-sha256")
    try:
        config = QualityConfig.from_json(args.config) if args.config else QualityConfig()
        version = FileVersion(*version_fields) if args.document_id else None
        result = inspect_patch(
            args.image, config, output_dir=args.output, file_version=version,
            source_downsample=args.source_downsample,
        )
    except (ValueError, TypeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, allow_nan=False))


if __name__ == "__main__":
    main()
