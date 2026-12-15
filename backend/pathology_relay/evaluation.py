"""Score a human review sheet. Blank labels do not produce an accuracy number."""

from __future__ import annotations

from typing import Any

REVIEWED = {"正确", "错误", "遗漏"}


def score_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    labeled = [row for row in rows if str(row.get("审核结论") or "").strip() in REVIEWED]
    if not labeled:
        return {
            "metrics_computed": False,
            "reason": "human_labels_incomplete",
            "reviewed_rows": 0,
            "pending_rows": len(rows),
        }
    correct = [row for row in labeled if row["审核结论"] == "正确"]
    wrong = [row for row in labeled if row["审核结论"] == "错误"]
    missed = [row for row in labeled if row["审核结论"] == "遗漏"]
    predicted = correct + wrong
    precision = len(correct) / len(predicted) if predicted else None
    recall_denom = len(correct) + len(missed)
    recall = len(correct) / recall_denom if recall_denom else None
    f1 = None
    if precision is not None and recall is not None and precision + recall:
        f1 = 2 * precision * recall / (precision + recall)
    exact = len(correct) / len(labeled) if labeled else None
    located = 0
    located_base = 0
    unsupported = 0
    by_field: dict[str, dict[str, int]] = {}
    for row in labeled:
        field = str(row.get("字段类型") or "")
        bucket = by_field.setdefault(field, {"正确": 0, "错误": 0, "遗漏": 0})
        bucket[row["审核结论"]] += 1
        if row["审核结论"] in {"正确", "错误"} and str(row.get("模型预测值") or "").strip():
            located_base += 1
            locator = str(row.get("页码") or "").strip() or str(row.get("单元格") or "").strip()
            if str(row.get("原文证据") or "").strip() and locator:
                located += 1
            if not str(row.get("原文证据") or "").strip():
                unsupported += 1
    return {
        "metrics_computed": True,
        "scope": "reviewed_rows_only",
        "reviewed_rows": len(labeled),
        "pending_rows": len(rows) - len(labeled),
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "exact_match_rate": exact,
        "evidence_location_rate": (located / located_base) if located_base else None,
        "unsupported_prediction_rate": (unsupported / located_base) if located_base else None,
        "by_field": by_field,
    }
