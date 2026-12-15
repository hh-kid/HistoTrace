"""Evaluate frozen templates through the application's existing graph builder."""
from argparse import ArgumentParser
from collections import Counter
import hashlib
import json
from pathlib import Path
from statistics import median
import sys
from time import perf_counter_ns
from uuid import UUID

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1] / "backend"
sys.path.insert(0, str(BACKEND))

from app.graph_supplement import confirmed_cross_hospital_paths, cross_hospital_action
from pathology_kg.handover import HEADERS, ReviewedMapping, capture_handover_rows, inferred_header_field
from pathology_kg.model import header_key
from pathology_kg.relay import build_relay_graph

MODES = ("built_in", "accept_all", "correct_candidates_only")
VERIFICATION = {"verification_status": "needs_review"}


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def document_id(number):
    return str(UUID(int=number))


def table_blocks(case):
    columns = [item["header"] for item in case["columns"]]
    if case["layout"] == "pairs":
        rows = [(header, value) for values in case["rows"] for header, value in zip(columns, values, strict=True)]
    else:
        rows = [columns, *case["rows"]]
    return [
        {"sheet": "交接记录", "cell_range": f"{chr(65 + column)}{row}", "text": text}
        for row, values in enumerate(rows, 1)
        for column, text in enumerate(values)
        if text
    ]


def candidate(value, evidence=None, confidence=0.99, bbox=None):
    return {"candidates": [{
        "value": value, "page": 1, "confidence": confidence, "extraction_status": "evidence_checked",
        "evidence_text": evidence, "bbox": bbox,
    }]}


def asset(number, role, fields=None, rows=None):
    return {"role": role, "document_id": document_id(number), "version": 1, "source_org": "评测语料",
            "analysis": {"status": "completed", "fields": fields or {}, "kg_handover_rows": rows or []}}


def extraction_inputs(case, rows):
    data = case["specimens"]
    sample, block = data["origin_sample"], data["origin_block"]
    identity = {"institution": candidate(data["origin_org"]), "pathology_id": candidate(data["origin_accession"]),
                "sample_id": candidate(sample)}
    pair = data.get("requisition_evidence", f"样本 {sample} 对应蜡块 {block}")
    label = {
        "institution": candidate(data["receiving_org"]),
        "pathology_id": candidate(data["receiving_accession"]),
        "slide_id": candidate(data["receiving_slide"], confidence=data["label_confidence"], bbox=[.31, .20, .19, .12]),
    }
    sources = [
        asset(1, "report", identity), asset(2, "requisition", {**identity, "block_id": candidate(block, pair)}),
        asset(3, "label", label), asset(4, "handover", rows=rows),
    ]
    return [item for item in sources if item["role"] not in case["missing_roles"]]


def expected_paths(case):
    if not case["expect_path"]:
        return set()
    data = case["specimens"]
    origin = data["origin_org"], data["origin_accession"]
    return {(
        ("slide", data["receiving_org"], data["receiving_accession"], data["receiving_slide"]),
        ("block", *origin, data["origin_block"]), ("sample", *origin, data["origin_sample"]),
        ("report", *origin, document_id(1)),
    )}


def graph_paths(graph):
    nodes = {item["id"]: item for item in graph["nodes"]}
    return {
        tuple((node["kind"], node["issuing_org"], node["scope"], node["number"])
              for node in (nodes[node_id] for node_id in path["node_ids"]))
        for path in confirmed_cross_hospital_paths(graph)
    }


def graph_score(graph, expected):
    predicted = graph_paths(graph)
    return {
        "tp": len(predicted & expected), "fp": len(predicted - expected), "fn": len(expected - predicted),
        "predicted_paths": sorted(predicted), "action": cross_hospital_action(graph),
        "finding_reasons": sorted({item["reason"] for item in graph["relay_findings"]}),
        "extraction_sha256": graph["versions"]["relay_input_sha256"],
        "mapping_sha256": graph["versions"]["handover_mapping_sha256"],
    }


def mappings_for_review(case, proposals, *, correct_only):
    gold = {header_key(item["header"]): item["gold"] for item in case["columns"]}
    aliases = {
        header: {"field": field, "reference": case["id"], "reviewed_by": "SYNTHETIC-EVAL"}
        for header, field in proposals.items()
        if not correct_only or gold.get(header) == field
    }
    return ReviewedMapping("evaluation/correct-only" if correct_only else "evaluation/accept-all", aliases)


def evaluate_case(case):
    case_id = document_id(1000 + int(case["id"][1:]))
    start = perf_counter_ns()
    rows = capture_handover_rows(table_blocks(case))
    sources = extraction_inputs(case, rows)
    base = build_relay_graph(case_id, sources, VERIFICATION)
    runtime_ms = (perf_counter_ns() - start) / 1_000_000
    proposals = {item["header"]: item["suggested_field"] for item in base["mapping_candidates"]}
    expected = expected_paths(case)
    paths = {"built_in": graph_score(base, expected)}
    for mode in MODES[1:]:
        approved = mappings_for_review(case, proposals, correct_only=mode == "correct_candidates_only")
        graph = build_relay_graph(case_id, sources, VERIFICATION, approved)
        paths[mode] = graph_score(graph, expected)
        assert paths[mode]["extraction_sha256"] == paths["built_in"]["extraction_sha256"]

    score_columns = case["columns"] if "handover" not in case["missing_roles"] else []
    fields = []
    for item in score_columns:
        key = header_key(item["header"])
        fields.append({**item, "built_in": HEADERS.get(key), "suggestions": HEADERS.get(key) or proposals.get(key)})
    return {"id": case["id"], "title": case["title"], "fields": fields, "expected_paths": sorted(expected),
            "paths": paths, "runtime_ms": round(runtime_ms, 3), "proposals": base["mapping_candidates"]}


def evaluate_public_form(form):
    # Public blank forms have no values or transfer rows. Score contextual header
    # inference only and preserve the published context as its evidence basis.
    return {
        "id": form["id"], "page": form["page"], "url": form["url"],
        "fields": [
            {"header": header, "gold": gold, "context": context, "built_in": HEADERS.get(header_key(header)),
             "suggestions": HEADERS.get(header_key(header)) or inferred_header_field(header, context)}
            for header, gold, context in form["fields"]
        ],
        "path_evaluated": False,
    }


def ratio(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def field_metrics(records, mode):
    tp = sum(row[mode] is not None and row[mode] == row["gold"] for row in records)
    fp = sum(row[mode] is not None and row[mode] != row["gold"] for row in records)
    fn = sum(row["gold"] is not None and row[mode] != row["gold"] for row in records)
    tn = sum(row[mode] is None and row["gold"] is None for row in records)
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "n": len(records),
            "accuracy": ratio(tp + tn, len(records)), "precision": ratio(tp, tp + fp),
            "recall": ratio(tp, tp + fn), "f1": ratio(2 * tp, 2 * tp + fp + fn),
            "coverage": ratio(tp + fp, len(records))}


def row_match_metrics(corpus):
    true_positive = false_positive = false_negative = 0
    exact_cases = tested_cases = 0
    for case in corpus:
        if "handover" in case["missing_roles"]:
            continue
        blocks = table_blocks(case)
        actual_rows = capture_handover_rows(blocks)
        predicted = Counter()
        for row in actual_rows:
            for cell in row["cells"]:
                if cell.get("cell") and cell.get("value"):
                    predicted[(header_key(cell["header"]), cell["header_cell"], cell["cell"], cell["value"].strip())] += 1

        expected = Counter()
        headers = [column["header"] for column in case["columns"]]
        if case["layout"] == "pairs":
            physical_row = 1
            for values in case["rows"]:
                for header, value in zip(headers, values, strict=True):
                    if value:
                        expected[(header_key(header), f"A{physical_row}", f"B{physical_row}", value.strip())] += 1
                    physical_row += 1
        else:
            for row_number, values in enumerate(case["rows"], start=2):
                for column, (header, value) in enumerate(zip(headers, values, strict=True)):
                    if value:
                        address = f"{chr(65 + column)}{row_number}"
                        expected[(header_key(header), f"{chr(65 + column)}1", address, value.strip())] += 1

        true_positive += sum((expected & predicted).values())
        false_positive += sum((predicted - expected).values())
        false_negative += sum((expected - predicted).values())
        tested_cases += 1
        exact_cases += expected == predicted

    precision = ratio(true_positive, true_positive + false_positive)
    recall = ratio(true_positive, true_positive + false_negative)
    return {
        "scope": "internal_structured_table_fixtures_before_ocr",
        "tested_cases": tested_cases,
        "exact_case_match": ratio(exact_cases, tested_cases),
        "tp_cells": true_positive,
        "fp_cells": false_positive,
        "fn_cells": false_negative,
        "precision": precision,
        "recall": recall,
        "f1": ratio(2 * true_positive, 2 * true_positive + false_positive + false_negative),
    }


def path_decision_metrics(path_summary):
    metrics = {}
    for mode, row in path_summary.items():
        tp, fp, fn = row["tp"], row["fp"], row["fn"]
        tn = row["negative_cases"] - row["negative_cases_with_fp"]
        precision = ratio(tp, tp + fp)
        recall = ratio(tp, tp + fn)
        metrics[mode] = {
            "tp": tp, "tn": tn, "fp": fp, "fn": fn,
            "accuracy": ratio(tp + tn, tp + tn + fp + fn),
            "precision": precision,
            "recall": recall,
            "specificity": ratio(tn, tn + fp),
            "f1": ratio(2 * tp, 2 * tp + fp + fn),
        }
    return metrics


def evaluate(corpus):
    cases = [evaluate_case(case) for case in corpus["synthetic_cases"]]
    public_forms = [evaluate_public_form(form) for form in corpus["public_forms"]]
    summaries = {}
    for name, group in (("synthetic", cases), ("public", public_forms)):
        fields = [row for record in group for row in record["fields"]]
        summaries[name] = {mode: field_metrics(fields, mode) for mode in ("built_in", "suggestions")}
    novel = [row for record in cases for row in record["fields"] if row["built_in"] is None]
    summaries["non_dictionary"] = {mode: field_metrics(novel, mode) for mode in ("built_in", "suggestions")}
    path_summary = {}
    for mode in MODES:
        total = Counter()
        for row in cases:
            total.update({metric: row["paths"][mode][metric] for metric in ("tp", "fp", "fn")})
        path_summary[mode] = {
            **total, "negative_cases_with_fp": sum(not row["expected_paths"] and bool(row["paths"][mode]["fp"]) for row in cases),
            "positive_cases": sum(bool(row["expected_paths"]) for row in cases),
            "negative_cases": sum(not row["expected_paths"] for row in cases),
        }
    return {"fixture_version": corpus["version"], "fixture_sha256": file_hash(HERE / "fixtures.json"),
            "backend_sha256": {name: file_hash(BACKEND / name) for name in sorted((
                "pathology_kg/handover.py", "pathology_kg/relay.py", "pathology_kg/model.py",
                "pathology_kg/graph.py", "app/graph_supplement.py",
            ))},
            "field_summary": summaries, "path_summary": path_summary,
            "handover_row_match": row_match_metrics(corpus["synthetic_cases"]),
            "path_decision_classification": path_decision_metrics(path_summary),
            "median_case_runtime_ms": round(median(row["runtime_ms"] for row in cases), 3),
            "synthetic_cases": cases, "public_forms": public_forms}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "results.json")
    args = parser.parse_args()
    fixtures = json.loads((HERE / "fixtures.json").read_text(encoding="utf-8"))
    results = evaluate(fixtures)
    write_json(args.output, results)
    print(json.dumps({key: results[key] for key in (
        "field_summary", "path_summary", "handover_row_match", "path_decision_classification",
    )}, indent=2))
