"""Read explicit origin and receiving identifiers from a single handover row."""

from collections import defaultdict
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re

from .model import digest, header_key
from .ontology_builder import rank_header_mapping


LEGACY_PROFILE = "relay-phase12/1"
CURRENT_PROFILE = "relay-phase12/2"
HEADERS = {
    "来源机构": "origin_org",
    "送检机构": "origin_org",
    "原机构": "origin_org",
    "原病理号": "origin_accession",
    "原蜡块号": "origin_block",
    "原蜡块编号": "origin_block",
    "蜡块编号": "origin_block",
    "蜡块": "origin_block",
    "接收机构": "receiving_org",
    "接收病理号": "receiving_accession",
    "接收切片": "receiving_slide",
    "接收切片号": "receiving_slide",
    "交接单号": "transfer_ref",
}
CROSS_HEADERS = {"接收机构", "接收病理号", "接收切片号", "交接单号", "原机构", "原蜡块号", "原蜡块编号"}
SUGGESTED_HEADERS = {
    "原发号机构": "origin_org",
    "原院病理号": "origin_accession",
    "原院蜡块号": "origin_block",
    "接收方机构": "receiving_org",
    "接收方登记号": "receiving_accession",
    "接收方切片号": "receiving_slide",
    "交接登记号": "transfer_ref",
}
REQUIRED_FIELDS = set(HEADERS.values())
CELL = re.compile(r"([A-Z]{1,3})([1-9][0-9]{0,4}|100000)")
HEADER_PARTS = {
    "origin_org": (r"原院|原始|原发|来源|送检|出具", r"机构|医院"),
    "origin_accession": (r"原院|原始|原发|来源|送检|出具", r"病理[号编]|登记[号编]"),
    "origin_block": (r"原院|原始|原发|来源|送检", r"蜡块"),
    "receiving_org": (r"接收|受理|接诊|复核", r"机构|医院"),
    "receiving_accession": (r"接收|受理|接诊|复核", r"病理[号编]|登记[号编]"),
    "receiving_slide": (r"接收|受理|接诊|复核", r"切片[号编]|玻片[号编]"),
    "transfer_ref": (r"交接|移交|转交", r"单号|登记号|凭证号|编号"),
}


def inferred_header_field(header, context=""):
    if not 3 <= len(header) <= 40 or not re.fullmatch(r"[\w（）() /-]+", header):
        if header_key(header) != "block#":
            return None
    normalized_header = header.casefold()
    if any(term in normalized_header for term in ("历史", "既往", "前次", "上次", "historical", "previous", "prior")):
        return None
    if (re.search(r"本次|本轮", header) and re.search(r"复审|复核", header)
            and re.search(r"流水|编号|登记", header)):
        return "receiving_accession"
    if "二阅" in header and re.search(r"流水|代码|编号", header):
        return "receiving_accession"
    fields = [field for field, (side, subject) in HEADER_PARTS.items()
              if re.search(side, header) and re.search(subject, header)]
    if len(fields) == 1:
        return fields[0]

    normalized = re.sub(r"[^a-z]+", " ", f"{header} {context}".casefold()).strip()
    if header_key(header) == "block#" and "paraffin" in normalized and "frozen" not in normalized:
        return "origin_block"
    return None


def is_historical_identifier_header(header):
    normalized = header.casefold()
    has_historical_scope = any(
        term in normalized for term in ("历史", "既往", "前次", "上次", "historical", "previous", "prior")
    )
    has_identifier_subject = any(
        term in normalized for term in ("病理", "登记", "受理", "切片", "玻片", "accession", "pathology", "slide")
    )
    return has_historical_scope and has_identifier_subject


def structural_header_field(header, context=""):
    field = inferred_header_field(header, context)
    if field or not is_historical_identifier_header(header):
        return field
    current_scope_header = re.sub(
        r"历史|既往|前次|上次|historical|previous|prior", "", header, flags=re.IGNORECASE
    )
    return inferred_header_field(current_scope_header, context)


@dataclass(frozen=True)
class ReviewedMapping:
    version: str = CURRENT_PROFILE
    aliases: dict = field(default_factory=dict)

    @property
    def headers(self):
        return {**HEADERS, **{header: detail["field"] for header, detail in self.aliases.items()}}

    @property
    def fingerprint(self):
        return digest({"version": self.version, "aliases": self.aliases})


def load_reviewed_mapping():
    path = os.getenv("PATHOLOGY_KG_MAPPING")
    if not path:
        return ReviewedMapping()
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("跨院图谱映射需要 JSON 对象")
    version, aliases = data.get("version"), data.get("aliases")
    if (data.get("status") != "approved" or not isinstance(version, str)
            or not re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", version)
            or version in {LEGACY_PROFILE, CURRENT_PROFILE} or not isinstance(aliases, dict)
            or not 1 <= len(aliases) <= 40):
        raise ValueError("跨院图谱映射需要通过审核并使用独立版本号")
    for header, detail in aliases.items():
        if (not header or header_key(header) != header or len(header) > 80 or header in HEADERS
                or not isinstance(detail, dict) or not isinstance(detail.get("field"), str)
                or detail["field"] not in REQUIRED_FIELDS
                or any(not isinstance(detail.get(key), str) or not detail[key].strip()
                       for key in ("reference", "reviewed_by"))):
            raise ValueError("跨院图谱映射必须附审核人及来源，已有字段不能重定义")
    return ReviewedMapping(version, aliases)


def capture_handover_rows(blocks, mapping=None):
    """Keep auditable cell pairs for recognized or proposed handover fields."""
    mapping = mapping or ReviewedMapping()
    vocabulary = {**SUGGESTED_HEADERS, **mapping.headers}
    positions = {}
    for block in blocks:
        sheet, address, raw = block.get("sheet"), block.get("cell_range"), block.get("text")
        cell = CELL.fullmatch(address or "")
        if not sheet or not cell or not raw:
            continue
        column = 0
        for letter in cell[1]:
            column = column * 26 + ord(letter) - 64
        context = block.get("context")
        if not isinstance(context, str):
            context = ""
        context_evidence = block.get("context_evidence")
        if not isinstance(context_evidence, list):
            context_evidence = []
        positions[sheet, int(cell[2]), column] = (address, raw.strip(), context, context_evidence)

    by_row = defaultdict(dict)
    for (sheet, row, column), item in positions.items():
        by_row[sheet, row][column] = item
    templates = {}
    records = []
    for (sheet, row), columns in sorted(by_row.items()):
        headers = {column: (address, header_key(raw), context, context_evidence)
                   for column, (address, raw, context, context_evidence) in columns.items()
                   if header_key(raw) in vocabulary or is_historical_identifier_header(header_key(raw))}
        # Infer candidates only alongside recognized handover fields so arbitrary cells stay out.
        recognized_fields = {
            vocabulary.get(header) or structural_header_field(header, context)
            for _, header, context, _ in headers.values()
        }
        if len({field for field in recognized_fields if field}) >= 3:
            headers.update({
                column: (address, header_key(raw), context, context_evidence)
                for column, (address, raw, context, context_evidence) in columns.items()
                if column not in headers and inferred_header_field(header_key(raw), context)
            })
        if REQUIRED_FIELDS <= {vocabulary.get(header) or structural_header_field(header, context)
                               for _, header, context, _ in headers.values()} and not any(
            column + 1 in columns and column + 1 not in headers for column in headers
        ):
            templates[sheet] = (row, headers)
            continue
        if any(header in CROSS_HEADERS or (header not in HEADERS and not is_historical_identifier_header(header))
               for _, header, _, _ in headers.values()):
            header_row = row
            cells = [handover_cell(header, address, columns.get(column + 1), vocabulary, context, context_evidence)
                     for column, (address, header, context, context_evidence) in sorted(headers.items())]
        elif sheet in templates:
            header_row, columns_by_field = templates[sheet]
            cells = [handover_cell(header, address, columns.get(column), vocabulary, context, context_evidence)
                     for column, (address, header, context, context_evidence) in sorted(columns_by_field.items())]
        else:
            continue
        if any(cell["value"] for cell in cells):
            records.append({"locator": {"kind": "table_row", "sheet": sheet, "row": row},
                            "header_row": header_row, "cells": cells})
    return records


def handover_cell(header, address, entry, vocabulary, context="", context_evidence=None):
    value_cell, value = entry[:2] if entry else (None, None)
    if value is not None and (header_key(value) in vocabulary or len(value) > 160 or "\x00" in value
                              or value.casefold() in {"n/a", "unknown", "none", "null", "待补", "未知", "-", "--"}):
        value_cell, value = None, None
    result = {"header": header, "header_cell": address, "cell": value_cell, "value": value}
    if context:
        result["context"] = context
        result["context_evidence"] = context_evidence or []
    return result


def mapped_fields(row, vocabulary):
    fields = defaultdict(list)
    for cell in row["cells"]:
        if cell["header"] in vocabulary:
            fields[vocabulary[cell["header"]]].append(cell)
    return fields


def handover_comparison_fields(rows, vocabulary):
    fields = {
        "origin_org": "institution",
        "origin_accession": "pathology_id",
        "origin_block": "block_id",
        "receiving_slide": "slide_id",
    }
    candidates = defaultdict(list)
    for row in rows:
        values = mapped_fields(row, vocabulary)
        if any(len(values[key]) != 1 or not values[key][0]["value"] for key in fields):
            continue
        for key, field in fields.items():
            cell = values[key][0]
            candidates[field].append({
                "value": cell["value"], "sheet": row["locator"]["sheet"], "cell_range": cell["cell"],
                "evidence_text": f'{cell["header"]}：{cell["value"]}', "extraction_status": "evidence_checked",
            })
    return {field: {"candidates": items} for field, items in candidates.items()}


def proposed_handover_mappings(rows, ref, mapping):
    """Return explainable low-resource mappings with evidence anchors."""
    proposals = defaultdict(list)
    headers = {**SUGGESTED_HEADERS, **mapping.headers}
    supporting_rows = defaultdict(set)
    contexts_by_header = defaultdict(list)
    frequency = defaultdict(int)
    for row in rows:
        row_fields = {
            headers.get(cell["header"]) or structural_header_field(cell["header"], cell.get("context", ""))
            for cell in row["cells"]
        }
        row_support = len({field for field in row_fields if field})
        for cell in row["cells"]:
            header = cell["header"]
            context = cell.get("context", "")
            inferred = inferred_header_field(header, context)
            if header not in HEADERS and (header in headers or inferred or row_support >= 3):
                frequency[header] += 1
                if context and context not in contexts_by_header[header]:
                    contexts_by_header[header].append(context)
                if row_support >= 3:
                    supporting_rows[header].add((row["locator"].get("sheet"), row["locator"].get("row")))
            if header not in HEADERS and cell["value"] and (header in headers or inferred or row_support >= 3):
                anchor = {**ref, "locator": {**row["locator"], "row": row["header_row"]}, "cell": cell["header_cell"]}
                if context:
                    anchor["context"] = context
                    anchor["context_evidence"] = cell.get("context_evidence", [])
                if anchor not in proposals[header]:
                    proposals[header].append(anchor)
    results = []
    for header, sources in sorted(proposals.items()):
        known_field = headers.get(header)
        contexts = contexts_by_header.get(header, [])
        support = rank_header_mapping(
            header,
            contexts,
            row_support=len(supporting_rows.get(header, set())),
            header_frequency=frequency[header],
            known_field=known_field,
        )
        inferred = known_field or inferred_header_field(header, contexts[0] if contexts else "")
        top_candidates = support["ranked_candidates"]
        suggested_field = (
            top_candidates[0]["field"]
            if support["decision"] == "human_review" and top_candidates
            else None
        )
        results.append({
            "header": header,
            "suggested_field": suggested_field,
            "reason": "known_header_alias" if header in headers else
                      "header_context_match" if any(source.get("context") for source in sources) else
                      "handover_row_structure" if not inferred else "header_role_and_subject_match",
            "status": "approved" if header in mapping.aliases else "proposed",
            "review": mapping.aliases.get(header),
            "evidence": sources,
            **support,
        })
    return results
