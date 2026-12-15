"""Read one SVS region with OpenSlide. Missing binaries are reported, not hidden."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def export_slide_region(svs_path: str | Path, output_dir: str | Path) -> dict[str, Any]:
    svs_path = Path(svs_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        import openslide
    except Exception as exc:
        logger.error("OpenSlide import failed: %s", exc)
        return {"status": "failed", "error": f"openslide_import: {type(exc).__name__}: {exc}", "source": str(svs_path)}
    try:
        slide = openslide.OpenSlide(svs_path)
    except Exception as exc:
        logger.error("OpenSlide could not open %s: %s", svs_path.name, exc)
        return {"status": "failed", "error": f"openslide_open: {type(exc).__name__}: {exc}", "source": str(svs_path)}
    try:
        width, height = slide.dimensions
        thumbnail = slide.get_thumbnail((512, 512))
        thumb_path = output_dir / f"{svs_path.stem}_thumbnail.png"
        thumbnail.save(thumb_path)
        location = _tissue_origin(thumbnail, width, height)
        region = slide.read_region((location["x"], location["y"]), 0, (512, 512)).convert("RGB")
        region_path = output_dir / f"{svs_path.stem}_region.png"
        region.save(region_path)
        return {
            "status": "ok",
            "error": None,
            "source": str(svs_path),
            "dimensions": [width, height],
            "level_count": int(slide.level_count),
            "vendor": slide.properties.get("openslide.vendor"),
            "objective_power": slide.properties.get("openslide.objective-power"),
            "region_level": 0,
            "region_origin_level0": [location["x"], location["y"]],
            "region_size": [512, 512],
            "tissue_pixel_fraction_thumbnail": location["tissue_fraction"],
            "thumbnail_path": str(thumb_path),
            "region_path": str(region_path),
        }
    except Exception as exc:
        logger.exception("slide region export failed")
        return {"status": "failed", "error": f"openslide_region: {type(exc).__name__}: {exc}", "source": str(svs_path)}
    finally:
        slide.close()


def _tissue_origin(thumbnail, full_width: int, full_height: int) -> dict[str, Any]:
    import numpy as np

    array = np.asarray(thumbnail.convert("RGB"))
    white = (array[:, :, 0] > 220) & (array[:, :, 1] > 220) & (array[:, :, 2] > 220)
    tissue = (~white).astype("float32")
    fraction = float(tissue.mean()) if tissue.size else 0.0
    height, width = tissue.shape
    window = 48 if min(height, width) > 64 else max(8, min(height, width) // 2)
    best_x, best_y, best_score = 0, 0, -1.0
    if height >= window and width >= window:
        integral = tissue.cumsum(axis=0).cumsum(axis=1)
        for top in range(0, height - window + 1, 4):
            for left in range(0, width - window + 1, 4):
                bottom = top + window - 1
                right = left + window - 1
                score = float(integral[bottom, right])
                if top:
                    score -= float(integral[top - 1, right])
                if left:
                    score -= float(integral[bottom, left - 1])
                if top and left:
                    score += float(integral[top - 1, left - 1])
                if score > best_score:
                    best_x, best_y, best_score = left, top, score
    center_x = best_x + window / 2
    center_y = best_y + window / 2
    scale_x = full_width / width
    scale_y = full_height / height
    x = int(center_x * scale_x) - 256
    y = int(center_y * scale_y) - 256
    x = max(0, min(x, max(full_width - 512, 0)))
    y = max(0, min(y, max(full_height - 512, 0)))
    return {"x": x, "y": y, "tissue_fraction": round(fraction, 4)}
