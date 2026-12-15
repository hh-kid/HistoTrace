"""Collect a reproducible cohort of open GDC pathology reports and slide previews."""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import urlopen
from uuid import UUID

import pymupdf
from PIL import Image, ImageStat

from pathology_relay.gdc.client import API_ROOT, DOWNLOAD_ROOT, GDCClient, GDCError, write_json
from pathology_relay.linkage.linker import build_links


PROJECTS = {"TCGA-BRCA": "乳腺癌", "TCGA-LUAD": "肺腺癌", "TCGA-COAD": "结肠腺癌"}
FILES = "file_id,file_name,file_size,md5sum,access,data_type,data_format,cases.case_id,cases.submitter_id"


def files(client, filters, size, *, expand="associated_entities"):
    return client.post_json("/files", {
        "filters": {"op": "and", "content": [
            {"op": "in", "content": {"field": name, "value": values}}
            for name, values in {"access": ["open"], **filters}.items()
        ]},
        "fields": FILES,
        "expand": expand,
        "size": size,
        "sort": "file_size:asc,file_id:asc",
    })["data"]["hits"]


def case_metadata(case_id):
    query = urlencode({"expand": "samples,samples.portions,samples.portions.slides"})
    with urlopen(f"{API_ROOT}/cases/{case_id}?{query}", timeout=20) as response:
        case = json.load(response)["data"]
    # Keep the identifiers used to form evidence links.
    return {
        "case_id": case["case_id"], "submitter_id": case["submitter_id"],
        "samples": [
            {
                "sample_id": sample["sample_id"], "submitter_id": sample["submitter_id"],
                "pathology_report_uuid": sample.get("pathology_report_uuid"),
                "portions": [
                    {
                        "portion_id": portion["portion_id"], "submitter_id": portion["submitter_id"],
                        "slides": [
                            {"slide_id": slide["slide_id"], "submitter_id": slide["submitter_id"]}
                            for slide in portion.get("slides", [])
                            if slide.get("slide_id") and slide.get("submitter_id")
                        ],
                    } for portion in sample.get("portions", [])
                    if portion.get("portion_id") and portion.get("submitter_id")
                ],
            } for sample in case.get("samples", [])
            if sample.get("sample_id") and sample.get("submitter_id")
        ],
    }


def linked_candidates(reports, slides):
    """Select a slide sharing the report sample and verify the UUIDs against the case tree."""
    case_id = str(UUID(reports[0]["cases"][0]["case_id"]))
    case = case_metadata(case_id)
    samples = {sample["sample_id"]: sample for sample in case["samples"]}
    for report in reports:
        for entity in report.get("associated_entities", []):
            sample = samples.get(entity.get("entity_id"))
            if entity["entity_type"] != "sample" or not sample or entity["entity_submitter_id"] != sample["submitter_id"]:
                continue
            registered = {
                slide["slide_id"]: slide["submitter_id"]
                for portion in sample["portions"] for slide in portion["slides"]
            }
            for slide in slides:
                matches = [
                    item for item in slide.get("associated_entities", [])
                    if item["entity_type"] == "slide"
                    and registered.get(item["entity_id"]) == item["entity_submitter_id"]
                ]
                if not matches:
                    continue
                links = build_links(report, case, [slide])
                portions = [
                    item for item in links["relations"]
                    if item["relation_type"] == "gdc_portion_has_slide"
                    and item["target_entity"]["id"] == matches[0]["entity_id"]
                ]
                if len(portions) == 1:
                    yield case, report, sample, slide, links, portions[0]


def slide_preview(file_id):
    for level in (9, 8, 10):
        url = f"{API_ROOT}/tile/{file_id}?level={level}&x=0&y=0"
        try:
            with urlopen(url, timeout=18) as response:
                raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                continue
            with Image.open(io.BytesIO(raw)) as preview:
                if preview.format != "PNG" or min(preview.size) < 16:
                    continue
                sizes = list(preview.size)
                channels = ImageStat.Stat(preview.convert("RGB")).stddev
                if max(channels) >= 8:
                    return url, raw, sizes, level
        except (URLError, OSError):
            continue
    raise GDCError("GDC slide tile unavailable")


def collect_case(project, reports, slides, root):
    for case, report, sample, slide, links, portion in linked_candidates(reports, slides):
        report_id = str(UUID(report["file_id"]))
        slide_id = str(UUID(slide["file_id"]))
        try:
            tile_url, pixels, dimensions, level = slide_preview(slide_id)
            with urlopen(f"{DOWNLOAD_ROOT}/{report_id}", timeout=20) as response:
                pdf = response.read(report["file_size"] + 1)
            if len(pdf) != report["file_size"] or hashlib.md5(pdf).hexdigest() != report["md5sum"].lower():
                continue
            with pymupdf.open(stream=pdf, filetype="pdf") as parsed:
                if not parsed.page_count or parsed.needs_pass:
                    continue
                pages = parsed.page_count
                text_pages = sum(bool(page.get_text().strip()) for page in parsed)
        except (URLError, GDCError, OSError, ValueError, RuntimeError):
            continue

        code = case["submitter_id"]
        relative = Path(project) / code
        directory = root / relative
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "report.pdf").write_bytes(pdf)
        (directory / "slide-preview.png").write_bytes(pixels)
        write_json(directory / "gdc-registration.json", links)
        record = {
            "project": project, "case_code": code, "case_id": case["case_id"],
            "sample_code": sample["submitter_id"], "sample_id": sample["sample_id"],
            "portion_code": portion["source_entity"]["submitter_id"],
            "slide_code": portion["target_entity"]["submitter_id"],
            "portion_slide_status": portion["verification_status"],
            "report_file_id": report_id, "report_pages": pages, "report_text_pages": text_pages,
            "report_md5": report["md5sum"], "report_sha256": hashlib.sha256(pdf).hexdigest(),
            "slide_file_id": slide_id, "slide_original_md5": slide["md5sum"],
            "slide_preview_level": level, "slide_preview_x": 0, "slide_preview_y": 0,
            "slide_preview_width": dimensions[0], "slide_preview_height": dimensions[1],
            "slide_preview_sha256": hashlib.sha256(pixels).hexdigest(),
            "case_url": f"https://portal.gdc.cancer.gov/cases/{case['case_id']}",
            "registration_url": f"{API_ROOT}/cases/{case['case_id']}?expand=samples,samples.portions,samples.portions.slides",
            "report_url": f"{DOWNLOAD_ROOT}/{report_id}",
            "report_metadata_url": f"{API_ROOT}/files/{report_id}?expand=associated_entities,cases",
            "slide_url": f"https://portal.gdc.cancer.gov/files/{slide_id}",
            "slide_metadata_url": f"{API_ROOT}/files/{slide_id}?expand=associated_entities,cases.samples",
            "preview_url": tile_url,
            "report_path": (relative / "report.pdf").as_posix(),
            "preview_path": (relative / "slide-preview.png").as_posix(),
            "registration_path": (relative / "gdc-registration.json").as_posix(),
        }
        print(project, code, record["portion_slide_status"], pages, flush=True)
        return record
    return None


def find_project_cases(client, project, count, root, excluded):
    reports = files(client, {
        "cases.project.project_id": [project], "data_type": ["Pathology Report"], "data_format": ["PDF"],
    }, max(60, count * 6))
    by_case = defaultdict(list)
    for report in reports:
        cases = report.get("cases", [])
        if len(cases) == 1 and cases[0]["submitter_id"] not in excluded:
            by_case[cases[0]["case_id"]].append(report)
    slides = files(client, {
        "cases.case_id": list(by_case), "data_type": ["Slide Image"], "data_format": ["SVS"],
    }, max(500, count * 20), expand="associated_entities,cases.samples")
    slides_by_case = defaultdict(list)
    for slide in slides:
        cases = slide.get("cases", [])
        if len(cases) == 1 and cases[0]["case_id"] in by_case:
            slides_by_case[cases[0]["case_id"]].append(slide)
    case_ids = list(slides_by_case)
    selected = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        offset = 0
        while offset < len(case_ids) and len(selected) < count:
            batch = case_ids[offset:offset + min(6, count - len(selected))]
            offset += len(batch)
            futures = [
                pool.submit(collect_case, project, by_case[case_id], slides_by_case[case_id], root)
                for case_id in batch
            ]
            for future in futures:
                try:
                    if row := future.result():
                        selected.append(row)
                except (URLError, GDCError, OSError, ValueError, KeyError) as error:
                    print(project, type(error).__name__, str(error), flush=True)
    return selected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--per-project", type=int, choices=range(1, 21), default=10)
    parser.add_argument("--exclude", action="append", default=[])
    args = parser.parse_args()
    client = GDCClient(timeout=25, retries=2)
    rows = []
    for project in PROJECTS:
        rows.extend(find_project_cases(client, project, args.per_project, args.output, set(args.exclude)))
    if not rows:
        raise SystemExit("No cases could be collected")
    write_json(args.output / "manifest.json", rows)
    with (args.output / "manifest.csv").open("w", newline="", encoding="utf-8-sig") as destination:
        writer = csv.DictWriter(destination, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print("Counts:", dict(Counter(row["project"] for row in rows)), flush=True)


if __name__ == "__main__":
    main()
