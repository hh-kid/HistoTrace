"""Score ontology suggestions on a separately curated, grouped JSONL set."""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

from .ontology_builder import ALGORITHM_VERSION, ABSTAIN_MARGIN, FIELD_LABELS, rank_header_mapping
from .handover import inferred_header_field


def evaluate(rows: list[dict]) -> dict:
    totals = Counter()
    unsupported = Counter()
    groups: dict[str, Counter] = defaultdict(Counter)
    errors = []
    scored_rows = []
    ablations = {
        "header_only": Counter(),
        "without_context": Counter(),
        "existing_rule_inference": Counter(),
    }

    for line_no, row in enumerate(rows, start=1):
        header = row.get("header")
        expected = row.get("expected_field")
        if not isinstance(header, str) or expected not in {*FIELD_LABELS, None}:
            raise ValueError(f"row {line_no}: invalid header or expected_field")
        contexts = row.get("contexts", [])
        if not isinstance(contexts, list) or any(not isinstance(item, str) for item in contexts):
            raise ValueError(f"row {line_no}: contexts must be strings")
        group = row.get("source_group", "unspecified")
        if not isinstance(group, str) or not group.strip():
            raise ValueError(f"row {line_no}: source_group must be non-empty")

        result = rank_header_mapping(
            header,
            contexts,
            row_support=int(row.get("row_support", 0)),
            header_frequency=int(row.get("header_frequency", 1)),
            known_field=row.get("known_field"),
        )
        ranked = result["ranked_candidates"]
        top = ranked[0]["field"] if ranked else None
        top3 = {item["field"] for item in ranked[:3]}
        abstained = result["decision"] == "abstain"
        metric = groups[group]

        # null means reviewers explicitly marked the header unsupported by the
        # current ontology. It is scored as a safety rejection task, not accuracy.
        if expected is None:
            totals["unsupported"] += 1
            metric["unsupported"] += 1
            unsupported["n"] += 1
            unsupported["abstained"] += int(abstained)
            unsupported["actionable"] += int(not abstained)
            continue

        header_only = rank_header_mapping(header, [], row_support=0, header_frequency=1)
        without_context = rank_header_mapping(
            header,
            [],
            row_support=int(row.get("row_support", 0)),
            header_frequency=int(row.get("header_frequency", 1)),
            known_field=row.get("known_field"),
        )
        existing_rule = inferred_header_field(header, " ".join(contexts))
        for name, prediction in (
            ("header_only", header_only["ranked_candidates"][0]["field"]
             if header_only["ranked_candidates"] else None),
            ("without_context", without_context["ranked_candidates"][0]["field"]
             if without_context["ranked_candidates"] else None),
            ("existing_rule_inference", existing_rule),
        ):
            ablations[name]["n"] += 1
            ablations[name]["correct"] += int(prediction == expected)

        totals["labeled"] += 1
        metric["labeled"] += 1
        scored_rows.append((result["support_score"], result["support_margin"], top == expected))
        top1_ok = top == expected
        top3_ok = expected in top3
        totals["top1_correct"] += int(top1_ok)
        totals["top3_correct"] += int(top3_ok)
        metric["top1_correct"] += int(top1_ok)
        metric["top3_correct"] += int(top3_ok)
        totals["abstained"] += int(abstained)
        metric["abstained"] += int(abstained)

        if not abstained:
            totals["covered"] += 1
            metric["covered"] += 1
            correct = top == expected
            totals["covered_correct"] += int(correct)
            metric["covered_correct"] += int(correct)

        if not top1_ok:
            errors.append({
                "line": line_no,
                "source_group": group,
                "header": header,
                "expected_field": expected,
                "top1_field": top,
                "decision": result["decision"],
                "decision_reason": result["decision_reason"],
                "support_score": result["support_score"],
                "support_margin": result["support_margin"],
            })

    def rates(counter: Counter) -> dict:
        labeled = counter["labeled"]
        covered = counter["covered"]
        return {
            **dict(counter),
            "top1_accuracy": counter["top1_correct"] / labeled if labeled else None,
            "top3_recall": counter["top3_correct"] / labeled if labeled else None,
            "coverage": covered / labeled if labeled else None,
            "selective_accuracy": counter["covered_correct"] / covered if covered else None,
            "abstention_rate": counter["abstained"] / labeled if labeled else None,
        }

    score_threshold_curve = []
    for threshold in range(40, 101, 5):
        covered = [
            correct for score, margin, correct in scored_rows
            if score >= threshold and margin >= ABSTAIN_MARGIN
        ]
        score_threshold_curve.append({
            "minimum_score": threshold,
            "minimum_margin": ABSTAIN_MARGIN,
            "covered": len(covered),
            "coverage": len(covered) / len(scored_rows) if scored_rows else None,
            "selective_risk": 1 - (sum(covered) / len(covered)) if covered else None,
        })

    return {
        "evaluation_version": 2,
        "algorithm": ALGORITHM_VERSION,
        "score_semantics": "evidence_points_not_probability",
        "source_group_count": len(groups),
        "labeled_metrics": rates(totals),
        "unsupported_header_rejection": {
            "explicitly_unsupported": unsupported["n"],
            "abstained": unsupported["abstained"],
            "actionable_false_accepts": unsupported["actionable"],
            "false_accept_rate": (
                unsupported["actionable"] / unsupported["n"] if unsupported["n"] else None
            ),
        },
        "score_threshold_risk_coverage": score_threshold_curve,
        "source_group_metrics": {name: rates(counter) for name, counter in sorted(groups.items())},
        "baseline_comparison": {
            name: {
                "n": counter["n"],
                "correct": counter["correct"],
                "top1_accuracy": counter["correct"] / counter["n"] if counter["n"] else None,
            }
            for name, counter in sorted(ablations.items())
        },
        "incorrect_top1": errors,
        "warning": "Report only for the supplied independent labels and source groups. The threshold curve is exploratory and must not be used to tune thresholds on the held-out groups. This tool does not create or certify an independent dataset.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("annotations", type=Path, help="UTF-8 JSONL with source_group and expected_field")
    parser.add_argument("--output", type=Path, help="Optional JSON report output path")
    args = parser.parse_args()

    rows = []
    for line_no, line in enumerate(args.annotations.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"Invalid JSON at line {line_no}: {exc.msg}") from None
        if not isinstance(row, dict):
            raise SystemExit(f"Expected an object at line {line_no}")
        rows.append(row)

    report = evaluate(rows)
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

