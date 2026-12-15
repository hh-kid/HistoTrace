"""Evaluate key-identifier OCR against GDC registration metadata for real reports."""

from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import sys
import time
import hashlib

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "outputs/gdc-pathology-public"
OUT = ROOT / "outputs/gdc-ml-evaluation"
SAMPLE_PATTERN = re.compile(r"TCGA-[A-Z0-9]{2}-[A-Z0-9]{4}-\d{2}[A-Z](?:-PR)?", re.I)
UUID_PATTERN = re.compile(r"(?<![A-F0-9])[A-F0-9]{8}-[A-F0-9]{4}-[A-F0-9]{4}-[A-F0-9]{4}-[A-F0-9]{12}(?![A-F0-9])", re.I)

sys.path.insert(0, str(ROOT / "backend"))
from pathology_relay.parser.ocr import OcrEngine


def canonical(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", value.upper())


def expected_report_uuid(registration: dict) -> str:
    relation = next(
        item for item in registration["relations"]
        if item["relation_type"] == "sample_pathology_report_uuid_matches_filename"
    )
    match = re.search(r"pathology_report_uuid=([0-9a-f-]{36})", relation["evidence_reference"], re.I)
    if match is None:
        raise ValueError("GDC registration is missing the report UUID filename token")
    return match.group(1).upper()


def ocr_pdf(path: Path, engine: OcrEngine, dpi: int) -> tuple[str, int, float]:
    started = time.perf_counter()
    pages = pymupdf.open(path)
    recognized = []
    for page in pages:
        image = page.get_pixmap(dpi=dpi, alpha=False).pil_image()
        recognized.extend(item["text"] for item in engine.recognize(image))
    return "\n".join(recognized), len(pages), (time.perf_counter() - started) * 1000


def score_field(rows: list[dict], field: str, presence_key: str) -> dict:
    eligible = [row for row in rows if row[presence_key]]
    predictions = [prediction for row in eligible for prediction in row[f"predicted_{field}"]]
    references = [row[f"expected_{field}"] for row in eligible]
    correct = sum(canonical(value) == canonical(row[f"expected_{field}"])
                  for row in eligible for value in row[f"predicted_{field}"])
    reference_count = len(references)
    precision = correct / len(predictions) if predictions else None
    recall = correct / reference_count if reference_count else None
    return {
        "metrics_computed": bool(reference_count),
        "gold_presence_basis": "Exact identifier appears in the GDC PDF native text layer and matches GDC registration metadata.",
        "reference_instances": reference_count,
        "predicted_instances": len(predictions),
        "true_positive": correct,
        "false_positive": len(predictions) - correct,
        "false_negative": reference_count - correct,
        "precision": precision,
        "recall": recall,
        "exact_case_accuracy": sum(
            any(canonical(value) == canonical(row[f"expected_{field}"])
                for value in row[f"predicted_{field}"])
            for row in eligible
        ) / len(eligible) if eligible else None,
    }


def main() -> None:
    if not os.getenv("PADDLE_PDX_CACHE_HOME"):
        raise RuntimeError("Set PADDLE_PDX_CACHE_HOME to the installed PaddleOCR model cache before running")
    manifest = json.loads((PUBLIC / "manifest.json").read_text(encoding="utf-8"))
    engine = OcrEngine(lang="en")
    if not engine.available:
        raise RuntimeError(f"PaddleOCR could not load: {engine.unavailable_reason}")

    dpi = 120
    cache_dir = OUT / "report-ocr-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, item in enumerate(manifest, 1):
        folder = PUBLIC / item["project"] / item["case_code"]
        registration = json.loads((folder / "gdc-registration.json").read_text(encoding="utf-8"))
        expected_sample = item["sample_code"]
        expected_uuid = expected_report_uuid(registration)
        report_path = folder / "report.pdf"
        report_sha256 = hashlib.sha256(report_path.read_bytes()).hexdigest()
        cache_path = cache_dir / f"{item['case_code']}.json"
        cached = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.is_file() else None
        if cached and cached.get("report_sha256") == report_sha256 and cached.get("dpi") == dpi:
            text, pages, elapsed_ms = cached["text"], cached["pages"], cached["ocr_ms"]
        else:
            text, pages, elapsed_ms = ocr_pdf(report_path, engine, dpi)
            cache_path.write_text(json.dumps({
                "case_code": item["case_code"], "report_sha256": report_sha256,
                "dpi": dpi, "text": text, "pages": pages, "ocr_ms": elapsed_ms,
            }, ensure_ascii=False, indent=2), encoding="utf-8")
        samples = sorted({match.group(0).upper() for match in SAMPLE_PATTERN.finditer(text)})
        uuids = sorted({match.group(0).upper() for match in UUID_PATTERN.finditer(text)})
        sample_matches = [value for value in samples if canonical(value).startswith(canonical(expected_sample))]
        with pymupdf.open(report_path) as native_pdf:
            native_text = "\n".join(page.get_text("text") for page in native_pdf)
        native_compact = canonical(native_text)
        rows.append({
            "case_code": item["case_code"],
            "source": "GDC public pathology report rasterized at 120 dpi",
            "report_pages": pages,
            "expected_sample_barcode": expected_sample,
            "expected_sample_id": expected_sample,
            "reference_visible_sample_barcode": canonical(expected_sample) in native_compact,
            "predicted_sample_barcodes": samples,
            "sample_barcode_matches": sample_matches,
            "expected_report_uuid": expected_uuid,
            "reference_visible_report_uuid": canonical(expected_uuid) in native_compact,
            "predicted_report_uuids": uuids,
            "sample_barcode_predicted": samples,
            "report_uuid_predicted": uuids,
            "ocr_ms": round(elapsed_ms, 3),
        })
        print(f"{index}/{len(manifest)} {item['case_code']} lines={len(text.splitlines())} {elapsed_ms:.0f}ms", flush=True)

    # Keep the exact tested identifier tokens as predictions. The report barcode includes
    # a '-PR' suffix in some source PDFs, so compare the GDC sample-code prefix separately.
    for row in rows:
        row["predicted_sample_id"] = sorted({
            re.sub(r"-PR$", "", value, flags=re.I)
            for value in row.pop("sample_barcode_predicted")
        })
        row["predicted_report_uuid"] = row.pop("report_uuid_predicted")

    report = {
        "evaluation_type": "real_public_report_ocr_identifier_fields",
        "dataset": "60 GDC public pathology reports across TCGA-BRCA, TCGA-COAD and TCGA-LUAD",
        "reference_source": "GDC case/sample registration plus pathology_report_uuid filename registration relation",
        "ocr_engine": f"PaddleOCR 3.7 PP-OCRv6 English pipeline, page rasterized at {dpi} dpi",
        "field_metrics": {
            "sample_barcode": score_field(rows, "sample_id", "reference_visible_sample_barcode"),
            "report_uuid": score_field(rows, "report_uuid", "reference_visible_report_uuid"),
        },
        "cases": rows,
        "limitations": [
            "This evaluates visual recognition of GDC sample barcodes and report UUIDs on public reports, not Chinese receiving-label OCR.",
            "The GDC sample barcode is a registry identifier and is not treated as the clinical pathology accession number.",
            "Report UUID truth is the token linked to the public GDC report filename. It is a document identifier, not a patient identifier.",
            "This benchmark does not measure report-field semantic extraction, diagnosis extraction, or OCR performance on hospital-issued labels.",
        ],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "report-ocr-metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["field_metrics"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
