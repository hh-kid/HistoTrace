"""Run slide-QC on real GDC WSI patches and compare blank calls to manual labels."""

from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/gdc-ml-evaluation"
sys.path.insert(0, str(ROOT / "backend"))

from pathology_relay.slides.config import QualityConfig
from pathology_relay.slides.quality import inspect_patch


def tissue_presence_metrics(rows: list[dict]) -> dict:
    counts = Counter()
    for row in rows:
        expected = row["gold_tissue_present"]
        predicted = row["predicted_tissue_present"]
        counts[(expected, predicted)] += 1
    tp = counts[(True, True)]
    tn = counts[(False, False)]
    fp = counts[(False, True)]
    fn = counts[(True, False)]
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    return {
        "n": len(rows), "tp": tp, "tn": tn, "fp": fp, "fn": fn,
        "accuracy": (tp + tn) / len(rows) if rows else None,
        "precision": precision,
        "recall": recall,
        "specificity": tn / (tn + fp) if tn + fp else None,
        "f1": 2 * precision * recall / (precision + recall) if precision is not None and recall is not None and precision + recall else None,
    }


def blank_detection_metrics(rows: list[dict]) -> dict:
    tp = sum(not row["gold_tissue_present"] and row["predicted_blank"] for row in rows)
    fn = sum(not row["gold_tissue_present"] and not row["predicted_blank"] for row in rows)
    fp = sum(row["gold_tissue_present"] and row["predicted_blank"] for row in rows)
    tn = sum(row["gold_tissue_present"] and not row["predicted_blank"] for row in rows)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    return {
        "n": len(rows), "tp": tp, "tn": tn, "fp": fp, "fn": fn,
        "accuracy": (tp + tn) / len(rows) if rows else None,
        "precision": precision,
        "recall": recall,
        "specificity": tn / (tn + fp) if tn + fp else None,
        "f1": 2 * precision * recall / (precision + recall) if precision is not None and recall is not None and precision + recall else None,
    }


def main() -> None:
    patches = json.loads((OUT / "patch-sampling.json").read_text(encoding="utf-8"))
    source = json.loads((OUT / "source.json").read_text(encoding="utf-8"))
    svs_path = OUT / source["local_path"]
    md5 = hashlib.md5(svs_path.read_bytes()).hexdigest()
    if md5 != source["md5sum"]:
        raise RuntimeError("GDC slide source MD5 does not match the source record")
    config = QualityConfig.from_json(ROOT / "backend/pathology_relay/slides/quality_parameters.json")
    rows = []
    for patch in patches:
        result = inspect_patch(OUT / patch["path"], config, source_downsample=1.0)
        blank = any(item["status"] == "suspected_blank" for item in result["findings"])
        rows.append({
            **patch,
            "gold_tissue_present": patch["gold_class"] != "blank",
            "predicted_tissue_present": not blank,
            "predicted_blank": blank,
            "tissue_fraction": result["tissue_fraction"],
            "focus_evidence_sufficient": result["focus_evidence_sufficient"],
            "suspected_defocus_fraction": result["suspected_defocus_fraction"],
            "findings": result["findings"],
            "algorithm_version": result["algorithm_version"],
            "parameter_version": result["parameter_version"],
            "parameter_sha256": result["parameter_sha256"],
            "image_sha256": result["image_sha256"],
            "inference_ms": result["inference_ms"],
        })

    report = {
        "evaluation_scope": "exploratory_public_wsi_patch_blank_detection",
        "source": {**source, "verified_md5": md5},
        "patch_count": len(rows),
        "case_count": 1,
        "rater_count": 1,
        "gold_definition": "One human visual review labeled whether any visible stained tissue is present in the original-resolution 512x512 patch.",
        "blank_detection": blank_detection_metrics(rows),
        "tissue_presence": tissue_presence_metrics(rows),
        "blank_detection_errors": {
            "tissue_misclassified_as_blank": [row["id"] for row in rows
                                               if row["gold_tissue_present"] and row["predicted_blank"]],
            "blank_missed": [row["id"] for row in rows
                             if not row["gold_tissue_present"] and not row["predicted_blank"]],
        },
        "algorithm_status_counts": dict(Counter(row["findings"][0]["status"] for row in rows)),
        "focus_evidence_sufficient_count": sum(row["focus_evidence_sufficient"] for row in rows),
        "focus_metric_interpretation": "Focus scores and suspect fractions are recorded, but no independent focus/blur reference labels are available, so no focus accuracy is reported.",
        "tissue_segmentation_interpretation": "Tissue presence is manually labeled. Pixel-level tissue masks are not available, so Dice/IoU are not reported.",
        "patches": rows,
    }
    (OUT / "slide-quality-metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "blank_detection": report["blank_detection"],
        "tissue_presence": report["tissue_presence"],
        "algorithm_status_counts": report["algorithm_status_counts"],
        "focus_evidence_sufficient_count": report["focus_evidence_sufficient_count"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
