"""Build versioned evidence paths with references scoped to one review."""

from secrets import token_hex

from app.document_review_advice import ROLE_LABELS
from app.graph_supplement import cross_hospital_action
from pathology_relay.linkage.case_chain import below_ocr_confidence, institution_names_match


RELATION_ROLES = {
    "institution": ("report", "handover"),
    "pathology_id": ("report", "handover"),
    "block_id": ("requisition", "handover"),
    "slide_id": ("handover", "label"),
}


def review_path(result: dict) -> tuple[dict, dict, list[str]]:
    by_role = {item["role"]: item for item in result["sources"]}
    relations = {row["field"]: row for row in result["relations"]}
    sources = [
        {"ref": f"S{index}", "role": role, "version": by_role.get(role, {}).get("version"),
         "analysis_status": by_role.get(role, {}).get("analysis_status", "not_selected"),
         "source_provenance": by_role.get(role, {}).get("source_provenance", "not_selected"),
         "extraction_provenance": by_role.get(role, {}).get("extraction_provenance", "not_selected")}
        for index, role in enumerate(ROLE_LABELS, 1)
    ]
    source_refs = {item["role"]: item["ref"] for item in sources}
    manifest_relations = []
    local = []
    operands = {}
    receipts = {}
    for index, (field, roles) in enumerate(RELATION_ROLES.items(), 1):
        row = relations.get(field, {})
        ref = f"R{index}"
        available = all(role in by_role for role in roles)
        manifest_relations.append({"ref": ref, "field": field, "source_refs": [source_refs[role] for role in roles],
                                   "available": available})
        local.append({"ref": ref, "field": field, "roles": roles, "status": row.get("verification_status", "not_compared"),
                      "evidence": [{"ref": f"{ref}-E{number}", **item}
                                   for number, item in enumerate(row.get("evidence", []), 1)]})
        if available:
            receipts[ref] = token_hex(6)
            operands[ref] = comparison_inputs(field, roles, local[-1]["evidence"], source_refs, receipts[ref])

    fields = result.get("field_verification", {"status": result["verification_status"], "reason": result["reason"]})
    reason = fields["reason"]
    if reason == "handover_missing":
        refs = [source_refs["handover"]]
    elif fields["status"] == "conflict":
        refs = [step["ref"] for step in local if step["status"] == "conflict"]
    elif reason == "identity_fields_missing":
        refs = [step["ref"] for step in local[:2] if step["status"] != "verified"]
    elif reason == "extraction_incomplete":
        refs = [source_refs[role] for role in ROLE_LABELS if role in result["incomplete_sources"]]
    elif reason == "requisition_missing":
        refs = [source_refs["requisition"]]
    elif reason == "block_link_missing":
        refs = [local[2]["ref"]]
    elif fields["status"] == "verified":
        refs = [step["ref"] for step in local]
    else:
        refs = [local[3]["ref"]]
    manifest = {"sources": sources, "relations": manifest_relations,
                "validation_scope": result.get("validation_scope", "source_documents")}
    return (
        {"manifest": manifest, "operands": operands, "receipts": receipts},
        {"sources": sources, "relations": local},
        sorted(refs),
    )


def comparison_inputs(field, roles, evidence, source_refs, receipt) -> dict:
    labels = {}
    sides = []
    for role in roles:
        items = []
        for item in evidence:
            if item["role"] != role:
                continue
            value = " ".join(str(item["value"]).split())
            if value not in labels:
                labels[value] = token_hex(4)
            items.append({
                "anchor_ref": item["ref"], "value_ref": labels[value],
                "position_kind": item["locator"]["kind"],
                "low_ocr": role == "label" and below_ocr_confidence(item),
            })
        sides.append({"source_ref": source_refs[role], "values": items})
    inputs = {"field": field, "sides": sides, "receipt": receipt}
    if field == "institution":
        values = {label: value for value, label in labels.items()}
        inputs["compatible_pairs"] = sorted({
            (left["value_ref"], right["value_ref"])
            for left in sides[0]["values"] for right in sides[1]["values"]
            if institution_names_match(values[left["value_ref"]], values[right["value_ref"]])
        })
    return inputs


def graph_review_snapshot(graph: dict) -> tuple[dict, dict, dict]:
    """Replace local identifiers with ticket-scoped references for graph traversal."""
    nodes = {node["id"]: f"N{index}" for index, node in enumerate(graph["nodes"], 1)}
    edges = {edge["id"]: f"E{index}" for index, edge in enumerate(graph["edges"], 1)}
    findings = {item["id"]: item for item in [*graph["findings"], *graph["relay_findings"]]}
    spans = {key: f"G{index}" for index, key in enumerate(findings, 1)}
    receipt = token_hex(6)
    nodes_by_id = {node["id"]: node for node in graph["nodes"]}
    blocked = {trace["start_node_id"] for trace in graph["traces"] if trace["breakpoints"]}
    outbound = {
        "nodes": [{"ref": nodes[node["id"]], "kind": node["kind"]} for node in graph["nodes"]],
        "edges": [
            {"ref": edges[edge["id"]], "source": nodes[edge["source"]], "target": nodes[edge["target"]],
             "relation": edge["relation"], "status": edge["status"],
             "cross_hospital_transfer": edge["relation"] == "slide_from_block"
             and nodes_by_id[edge["source"]]["issuing_org"] != nodes_by_id[edge["target"]]["issuing_org"]
             and any(proof["fields"].get("transfer_ref") for proof in edge["evidence"])}
            for edge in graph["edges"]
        ],
        "findings": [{"ref": spans[item["id"]], "anchor": nodes.get(item["anchor"]),
                      "status": item["status"], "reason": item["reason"]} for item in findings.values()],
        "blocked_slide_refs": sorted(nodes[node] for node in blocked),
        "receipt": receipt,
    }
    expected = {
        "report_paths": sorted([edges[edge] for edge in path["edge_ids"]]
                               for trace in graph["traces"] for path in trace["report_paths"]),
        "finding_refs": sorted(spans.values()),
        "action": cross_hospital_action(graph),
        "receipt": receipt,
    }
    local = {"node_refs": {ref: key for key, ref in nodes.items()},
             "edge_refs": {ref: key for key, ref in edges.items()},
             "finding_refs": {ref: key for key, ref in spans.items()}}
    return outbound, expected, local
