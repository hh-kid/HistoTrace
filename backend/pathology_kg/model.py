"""Validate evidence inputs and normalize the fields of approved templates."""

from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from uuid import UUID

KINDS = {"slide_label", "slide_handoff", "block_registry", "pathology_report", "report_handoff"}
ALIASES = {
    "切片号": "slide_no",
    "蜡块号": "block_no",
    "组织块编号": "block_no",
    "样本号": "sample_no",
    "送检样本号": "sample_no",
    "病理报告号": "report_no",
    "蜡块发号机构": "block_org",
    "蜡块编号域": "block_scope",
    "交接单号": "transfer_ref",
    "应交报告项目": "report_item",
}
FIELDS = set(ALIASES.values())


def require(condition, message):
    if not condition:
        raise ValueError(message)


def nonempty(value):
    return isinstance(value, str) and bool(value.strip()) and "\x00" not in value


def header_key(header):
    return unicodedata.normalize("NFKC", header).strip()


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def uuid_string(value, field):
    require(nonempty(value), f"{field} 需要 UUID")
    try:
        uid = str(UUID(value))
    except ValueError:
        raise ValueError(f"{field} 需要 UUID") from None
    require(value == uid, f"{field} 需要标准的小写 UUID")
    return uid


def validate_source(source):
    require(isinstance(source, dict), "输入需要 JSON 对象")
    uuid_string(source.get("case_id"), "case_id")
    records = source.get("records")
    require(isinstance(records, list), "records 需要是列表")
    versions = {}
    for index, record in enumerate(records, 1):
        prefix = f"records[{index - 1}]"
        require(isinstance(record, dict), f"{prefix} 需要对象")
        document = uuid_string(record.get("document_id"), f"{prefix}.document_id")
        version = record.get("version")
        require(type(version) is int and 1 <= version <= 2147483647, f"{prefix}.version 无效")
        require(versions.setdefault(document, version) == version, f"{document} 混入了多个原件版本")
        for field in ("source_org", "template"):
            require(nonempty(record.get(field)), f"{prefix}.{field} 需要非空字符串")
        require(record.get("scope") is None or nonempty(record["scope"]), f"{prefix}.scope 无效")
        require("issuing_org" not in record or nonempty(record["issuing_org"]), f"{prefix}.issuing_org 无效")
        require(isinstance(record.get("kind"), str) and record["kind"] in KINDS, f"{prefix}.kind 无效")
        fields = record.get("fields")
        require(isinstance(fields, dict), f"{prefix}.fields 需要对象")
        require(all(nonempty(k) and (v is None or isinstance(v, str)) for k, v in fields.items()),
                f"{prefix}.fields 的值需为字符串或 null，编号应保留原始前导零")
        require(len({header_key(k) for k in fields}) == len(fields), f"{prefix}.fields 存在重复表头")
        validate_locator(record.get("locator"), f"{prefix}.locator")
        if "header_locator" in record:
            validate_locator(record["header_locator"], f"{prefix}.header_locator")
        if "ocr_box" in record:
            box = record["ocr_box"]
            require(isinstance(box, list) and len(box) == 4 and
                    all(type(point) in (int, float) and math.isfinite(point) and point >= 0 for point in box)
                    and box[2] > box[0] and box[3] > box[1], f"{prefix}.ocr_box 需要 [x1,y1,x2,y2]")
    return versions


def validate_locator(locator, label):
    require(isinstance(locator, dict), f"{label} 需要对象")
    kind = locator.get("kind")
    if kind == "file":
        require(set(locator) == {"kind"}, f"{label} 无效")
    elif kind == "pdf_page":
        require(set(locator) == {"kind", "page"} and type(locator.get("page")) is int and
                locator["page"] >= 1, f"{label} 的 PDF 页码无效")
    elif kind == "table_row":
        require(set(locator) <= {"kind", "row", "sheet"} and type(locator.get("row")) is int
                and 1 <= locator["row"] <= 100000, f"{label} 的表格行号无效")
        sheet = locator.get("sheet")
        require(sheet is None or (nonempty(sheet) and len(sheet) <= 255), f"{label}.sheet 无效")
    else:
        raise ValueError(f"{label} 类型无效")


def load_mapping(config):
    require(isinstance(config, dict) and nonempty(config.get("version")), "映射需要 version")
    require(config.get("status") == "approved", "建图只接受明确审核通过的映射")
    require(isinstance(config.get("templates"), list), "映射需要 templates 列表")
    registry = {}
    for entry in config["templates"]:
        require(isinstance(entry, dict) and all(nonempty(entry.get(k)) for k in ("source_org", "template")),
                "模板需要 source_org 和 template")
        key = (entry["source_org"], entry["template"])
        require(key not in registry, f"重复模板映射 {key}")
        fields = entry.get("fields")
        require(isinstance(fields, dict) and all(nonempty(k) and isinstance(v, str) and v in FIELDS
                                                for k, v in fields.items()), f"无效模板字段映射 {key}")
        registry[key] = {header_key(k): v for k, v in fields.items()}
        require(len(registry[key]) == len(fields), f"模板包含重复表头 {key}")
    return registry


def normalize_fields(record, mapping):
    values = {}
    for header, raw in record["fields"].items():
        field = mapping.get(header_key(header))
        if field and raw and raw.strip():
            value = raw.strip()
            require(field not in values or values[field]["value"] == value,
                    f"同一原件位置对字段 {field} 有多个值，请拆分或核对提取结果")
            values.setdefault(field, {"header": header, "raw": raw, "value": value})
    return values


def original_ref(record, *, header=False):
    return {
        "document_id": record["document_id"],
        "version": record["version"],
        "locator": record.get("header_locator", record["locator"]) if header else record["locator"],
    }


def evidence(record, values):
    result = {
        "ref": original_ref(record),
        "source_org": record["source_org"],
        "issuing_org": record.get("issuing_org", record["source_org"]),
        "scope": record.get("scope"),
        "template": record["template"],
        "record_kind": record["kind"],
        "fields": {k: {"header": f["header"], "raw": f["raw"]} for k, f in values.items()},
    }
    if "ocr_box" in record:
        result["ocr_box"] = record["ocr_box"]
    if "field_evidence" in record:
        result["field_evidence"] = record["field_evidence"]
    return result


def propose_mappings(source, config):
    """Propose exact header aliases for review, without publishing the proposals."""
    validate_source(source)
    registry = load_mapping(config)
    proposals = {}
    for record in source["records"]:
        org, template = record["source_org"], record["template"]
        approved = registry.get((org, template), {})
        for header, raw in record["fields"].items():
            normalized = header_key(header)
            if normalized in approved or normalized not in ALIASES:
                continue
            key = (org, template, normalized)
            proposal = proposals.setdefault(key, {
                "source_org": org,
                "template": template,
                "header": header,
                "suggested_field": ALIASES[normalized],
                "reason": "known_header_alias",
                "examples": [],
            })
            example = {"header_ref": original_ref(record, header=True),
                       "record_ref": original_ref(record), "raw": raw}
            if example not in proposal["examples"]:
                proposal["examples"].append(example)
    return {"status": "proposed", "base_mapping_version": config["version"],
            "proposals": [proposals[key] for key in sorted(proposals)]}
