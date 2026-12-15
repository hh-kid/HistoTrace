"""Create an auditable inventory of real public GDC registration evidence."""

from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / "outputs/gdc-pathology-public"
MANIFEST = PUBLIC / "manifest.json"
OUTPUT_JSON = PUBLIC / "registration-evaluation.json"
OUTPUT_MD = PUBLIC / "registration-evaluation.md"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))
    relation_counts: Counter[str] = Counter()
    relation_statuses: Counter[str] = Counter()
    portion_slide_statuses: Counter[str] = Counter()
    summary_counts: dict[str, Counter[str]] = {}
    checks = Counter()
    pages = 0
    findings = []

    for row in rows:
        folder = PUBLIC / row["project"] / row["case_code"]
        report_path = folder / "report.pdf"
        preview_path = folder / "slide-preview.png"
        registration_path = folder / "gdc-registration.json"
        report_digest = file_sha256(report_path)
        preview_digest = file_sha256(preview_path)
        checks["report_sha256_match"] += report_digest == row["report_sha256"]
        checks["preview_sha256_match"] += preview_digest == row["slide_preview_sha256"]
        checks["registration_files_present"] += registration_path.is_file()

        document = pymupdf.open(report_path)
        report_pages = len(document)
        text_pages = sum(bool(page.get_text("text").strip()) for page in document)
        pages += report_pages
        checks["reports_with_text_layer"] += text_pages == report_pages

        registration = json.loads(registration_path.read_text(encoding="utf-8"))
        for key, value in registration.get("association_summary", {}).items():
            summary_counts.setdefault(key, Counter())[str(value)] += 1
        portion_slide_statuses[str(row.get("portion_slide_status", "unknown"))] += 1
        for relation in registration.get("relations", []):
            relation_counts[relation.get("relation_type", "unknown")] += 1
            relation_statuses[f"{relation.get('relation_type', 'unknown')}|{relation.get('verification_status', 'unknown')}"] += 1

        if report_digest != row["report_sha256"] or preview_digest != row["slide_preview_sha256"]:
            findings.append({"case_code": row["case_code"], "issue": "file_hash_mismatch"})

    result = {
        "evaluation_scope": "public_gdc_registration_evidence_only",
        "case_count": len(rows),
        "projects": dict(Counter(row["project"] for row in rows)),
        "public_assets": {
            "report_originals": len(rows),
            "slide_previews": len(rows),
            "registration_records": checks["registration_files_present"],
            "report_pages": pages,
            "reports_with_text_layer": checks["reports_with_text_layer"],
        },
        "integrity_checks": dict(checks),
        "gdc_association_summary_counts": {key: dict(counts) for key, counts in summary_counts.items()},
        "portion_slide_registration_status": dict(portion_slide_statuses),
        "relation_counts_by_type": dict(relation_counts),
        "relation_counts_by_type_and_status": dict(relation_statuses),
        "cross_hospital_transfer_records": dict(summary_counts.get("cross_hospital_transfer", Counter())),
        "findings": findings,
        "interpretation": (
            "GDC registry evidence describes public case, sample, portion, slide and file associations. "
            "It contains no hospital-to-hospital transfer record, hospital wax-block record, or receiving-hospital label. "
            "Report-to-specific-slide direct evidence remains unconfirmed where the registry only shares a sample."
        ),
        "sources": {
            "manifest": "manifest.json",
            "case_registration": "Each case folder's gdc-registration.json",
            "gdc_portal": "https://portal.gdc.cancer.gov/",
            "gdc_api_guide": "https://docs.gdc.cancer.gov/API/Users_Guide/Getting_Started/",
        },
    }
    OUTPUT_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# GDC 公开注册关系核验",
        "",
        "本结果只统计 GDC 真实公开病理报告、切片预览及 GDC 注册关系，不包含内部构造的跨院交接资料。",
        "",
        f"- 病例数：{result['case_count']}",
        f"- 项目分布：{', '.join(f'{key} {value} 例' for key, value in result['projects'].items())}",
        f"- 报告原件及文字层：{checks['report_sha256_match']}/{len(rows)} 份哈希匹配，"
        f"{checks['reports_with_text_layer']}/{len(rows)} 份报告可提取文字，共 {pages} 页",
        f"- 切片预览：{checks['preview_sha256_match']}/{len(rows)} 份哈希匹配",
        "",
        "## 注册关系状态",
        "",
    ]
    for key, counts in summary_counts.items():
        lines.append(f"- `{key}`：" + "，".join(f"{state} {count} 例" for state, count in counts.items()))
    lines.extend([
        "",
        "组织材料编号与切片条码编号段的逐例状态见 `portion_slide_registration_status`。报告和切片同属一个样本只能证明 GDC 样本级关联，不能证明报告正文明确指向该张切片。",
        "",
        "## 边界",
        "",
        "GDC 注册数据不含医院间交接记录、医院蜡块登记或接收院标签。因此本结果能量化公开病例注册链路和数据完整性，不能作为真实跨院交接准确率。",
        "",
        "逐病例原始关系和证据说明见各病例目录下的 `gdc-registration.json`。来源链接见 `manifest.json`。",
        "",
        "[NCI GDC 数据门户](https://portal.gdc.cancer.gov/) · [GDC API 文档](https://docs.gdc.cancer.gov/API/Users_Guide/Getting_Started/)",
    ])
    OUTPUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"evaluation": str(OUTPUT_JSON), "cases": len(rows),
                      "hashes": dict(checks), "portion_slide": dict(portion_slide_statuses)},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
