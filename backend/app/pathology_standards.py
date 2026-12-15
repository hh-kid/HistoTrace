"""Limit review citations to applicable public standards returned in this run."""

import hashlib
import json
import os
from pathlib import Path
from functools import lru_cache

from app.index_pathology_standards import CORPUS

SEARCH_TOOL = "knowledge_base_search"
CORPUS_DATA = json.loads(CORPUS.read_text(encoding="utf-8"))
STANDARDS = {entry["id"]: entry for entry in CORPUS_DATA["entries"]}
STANDARDS_INDEX_ID = os.getenv(
    "PATHOLOGY_NEXENT_STANDARDS_INDEX_ID", ""
).strip()
HANDOVER_INDEX_ID = os.getenv(
    "PATHOLOGY_NEXENT_HANDOVER_INDEX_ID", ""
).strip()
HANDOVER_CORPUS_DIR = Path(os.getenv(
    "PATHOLOGY_NEXENT_HANDOVER_CORPUS", str(CORPUS.parent / "handover")
))


def standard_source_uri(entry: dict) -> str:
    """Return a version-pinned Nexent source key separate from the canonical standard URL."""
    catalog_version = CORPUS_DATA["version"]
    return f"urn:pathology-standard:{catalog_version}:{entry['id']}"
@lru_cache(maxsize=1)
def _load_alignment_entries() -> dict[str, dict]:
    data = json.loads(CORPUS.read_text(encoding="utf-8"))
    return {item["id"]: item for item in data["entries"]}


QUERIES = {
    "verify_missing_evidence": (
        "跨院病理交接 发号机构 医院机构标识 编号命名空间 受理号 切片蜡块交接明细 交接凭证 FHIR-ISSUER FHIR-ORGANIZATION FHIR-DOCUMENTREFERENCE YALE-CONSULT",
        {"FHIR-ISSUER", "FHIR-ACCESSION", "FHIR-ORGANIZATION", "FHIR-DOCUMENTREFERENCE", "DICOM-ID", "YALE-CONSULT"},
    ),
    "resolve_conflict": (
        "病理交接冲突 原蜡块 来源标本 编号发号机构 FHIR-PARENT DICOM-ID",
        {"FHIR-PARENT", "FHIR-ISSUER", "DICOM-ID", "YALE-PREPARATION"},
    ),
    "review_originals": (
        "病理报告原页 标本来源 切片蜡块 病理报告基于的标本 FHIR-REPORT FHIR-PARENT",
        {"FHIR-REPORT", "FHIR-PARENT"},
    ),
}
LABEL_QUERY = (
    "数字切片标签 OCR 低置信 可见标本标签 容器与标本编号 DICOM-LABEL DICOM-ID",
    {"DICOM-LABEL", "DICOM-ID"},
)


def standards_query(graph, action):
    if action == "verify_missing_evidence":
        missing = {item["role"] for item in (graph.get("supplement") or {}).get("requested", [])}
        if "label" in missing and "handover" not in missing:
            return LABEL_QUERY
    return QUERIES[action]


HANDOVER_QUERIES = {
    "verify_missing_evidence": (
        "病理跨院交接缺少交接清单时应补充哪些来源机构、病例编号、样本、蜡块、切片、交接日期及原件定位字段。"
    ),
    "resolve_conflict": (
        "同一接收院切片可能对应多个原院蜡块时，如何记录冲突、核对机构命名空间、定位来源原件并阻止错误关系自动确认。"
    ),
    "review_originals": (
        "切片到蜡块、样本、病理报告的完整资料路径如何逐段核对原件位置及版本，并生成可追溯交接结果。"
    ),
}


def knowledge_search_scope() -> tuple[list[str], list[str], dict[str, dict[str, str]]]:
    """Return the narrowly scoped indices and exact source paths for review runs."""
    index_names = [name for name in (STANDARDS_INDEX_ID, HANDOVER_INDEX_ID) if name]
    paths = [standard_source_uri(entry) for entry in STANDARDS.values()
             if isinstance(entry.get("url"), str)]
    handover_sources: dict[str, dict[str, str]] = {}
    manifest_path = HANDOVER_CORPUS_DIR / "nexent-corpus-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        manifest = {}
    manifest_docs = {
        item["source_uri"]: item
        for item in manifest.get("documents", [])
        if isinstance(item, dict) and isinstance(item.get("source_uri"), str)
    } if manifest.get("validation_scope") == "internal_test" and manifest.get("index_id") == HANDOVER_INDEX_ID else {}

    if HANDOVER_CORPUS_DIR.is_dir() and manifest_docs:
        for path in sorted(HANDOVER_CORPUS_DIR.glob("*.txt")):
            if not path.is_file():
                continue
            try:
                uri = path.resolve().as_uri()
                checksum = hashlib.sha256(path.read_bytes()).hexdigest()
            except (OSError, ValueError):
                continue
            indexed = manifest_docs.get(uri, {})
            if (indexed.get("sha256") != checksum or indexed.get("nexent_status") != "COMPLETED"
                    or not isinstance(indexed.get("chunk_count"), int) or indexed["chunk_count"] < 1):
                continue
            paths.append(uri)
            handover_sources[uri] = {
                "filename": path.name,
                "validation_scope": "internal_test",
                "sha256": checksum,
            }
    return list(dict.fromkeys(index_names)), list(dict.fromkeys(paths)), handover_sources


def handover_query(action: str) -> str:
    return HANDOVER_QUERIES.get(action, HANDOVER_QUERIES["verify_missing_evidence"])


def checked_standards(ref, hits, applicable):
    """Resolve a model citation against Nexent hits and locally reviewed applicability."""
    if not isinstance(ref, str) or not ref:
        return []
    marker = ref.removeprefix("[[").removesuffix("]]")
    entries_by_id = _load_alignment_entries()
    entries = [entries_by_id[key] for key in sorted(applicable) if key in entries_by_id and any(
        filename == f"{key}.md"
        and url in {standard_source_uri(entries_by_id[key]), entries_by_id[key].get("url")}
        and marker in (key, cite)
        for filename, url, cite in hits
    )]
    return entries if len(entries) == 1 else []
