"""Translate a graph's cross-hospital breakpoints into a request for original evidence."""

HANDOVER_GAPS = {
    "handover_scope_conflict", "missing_unambiguous_handover_row", "label_number_conflict",
    "label_issuer_scope_unconfirmed", "cross_handover_row_unconfirmed", "cross_handover_parent_conflict",
    "cross_handover_alias_conflict", "origin_requisition_mismatch",
    "cross_handover_receiving_org_unmatched", "cross_handover_receiving_accession_unmatched",
    "cross_handover_receiving_slide_unmatched",
}
LABEL_GAPS = {"label_number_unconfirmed", "label_issuer_scope_unconfirmed", "cross_handover_row_unconfirmed"}
HANDOVER_FIELDS = ["来源机构", "原病理号", "原蜡块号", "接收机构", "接收病理号", "接收切片号", "交接单号"]
LABEL_FIELDS = ["接收机构", "接收病理号", "接收切片号"]


def confirmed_cross_hospital_paths(graph):
    nodes = {node["id"]: node for node in graph["nodes"]}
    edges = {edge["id"]: edge for edge in graph["edges"]}
    return [
        path for trace in graph["traces"] if not trace["breakpoints"]
        for path in trace["report_paths"]
        if nodes[path["node_ids"][0]]["issuing_org"] != nodes[path["node_ids"][1]]["issuing_org"]
        and any(proof["fields"].get("transfer_ref") for proof in edges[path["edge_ids"][0]]["evidence"])
    ]


def cross_hospital_action(graph):
    if any(item["status"] == "conflict" for item in [*graph["findings"], *graph["relay_findings"], *graph["edges"]]):
        return "resolve_conflict"
    if any(trace["report_paths"] and not trace["breakpoints"] for trace in graph["traces"]):
        return "review_originals"
    return "verify_missing_evidence"


def graph_supplement(graph):
    action = cross_hospital_action(graph)
    if action == "review_originals":
        return None
    findings = graph["relay_findings"]
    reasons = {finding["reason"] for finding in findings}
    if "cross_issuer_mapping_required" in reasons:
        return None
    slide = next((node for node in graph["nodes"] if node["kind"] == "slide"), None)
    label_gap = slide is None or "label_number_unconfirmed" in reasons or not slide["scope"]
    missing = {finding["roles"][0] for finding in findings if finding["reason"] == "source_not_selected"}
    requested = {}
    mismatches = {"report": "origin_report_sample_mismatch", "requisition": "origin_requisition_mismatch"}
    for role, title, fields in (
        ("report", "原院病理报告", ["原院机构", "原病理号", "样本号"]),
        ("requisition", "原院送检单", ["原院机构", "原病理号", "样本号与蜡块号的明确对应"]),
    ):
        if role in missing or mismatches[role] in reasons or any(item["roles"] == [role] and item["reason"] in {
            "missing_unambiguous_page_evidence", "explicit_sample_block_pair_missing",
        } for item in findings):
            requested[role] = {
                "role": role, "format": "PDF", "required_fields": fields,
                "instruction": f"请补交{title} PDF，需能查看" + "、".join(fields) + "。",
            }
    handover_gaps = reasons & HANDOVER_GAPS
    if label_gap:
        handover_gaps -= {"cross_handover_row_unconfirmed", "label_issuer_scope_unconfirmed"}
    if "handover" in missing or handover_gaps:
        requested["handover"] = {
            "role": "handover", "format": "XLSX", "required_fields": HANDOVER_FIELDS,
            "instruction": "请补交两院的正式交接清单。同一行需注明"
                           + "、".join(HANDOVER_FIELDS) + "，以确认接收院切片对应的原院蜡块。",
        }
    if label_gap:
        requested["label"] = {
            "role": "label", "format": "PNG/JPG", "required_fields": LABEL_FIELDS,
            "instruction": "请补交清楚显示接收机构、接收病理号和切片号的标签原图。",
        }
    if not requested:
        return None
    conflict = action == "resolve_conflict"
    instructions = [item["instruction"] for item in requested.values()]
    return {
        "priority": "high" if conflict else "pending",
        "title": "核对跨院交接冲突" if conflict else "补齐跨院切片关联证据",
        "requested": list(requested.values()),
        "draft": " ".join(instructions),
        "reason_refs": [item["id"] for item in findings if item["reason"] in HANDOVER_GAPS | LABEL_GAPS
                        | {"origin_report_sample_mismatch"}
                        or (len(item["roles"]) == 1 and item["roles"][0] in requested)],
    }
