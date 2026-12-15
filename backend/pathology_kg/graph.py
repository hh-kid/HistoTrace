"""Construct a case graph with evidence and trace confirmed paths to reports."""

from __future__ import annotations

import json
from collections import defaultdict
from uuid import NAMESPACE_URL, uuid5

from .model import digest, evidence, load_mapping, normalize_fields, validate_source

SCHEMA_VERSION = "case-graph/2"
RULE_VERSION = "evidence-rules/3"

SLIDE_BLOCK = "slide_from_block"
BLOCK_SAMPLE = "block_from_sample"
REPORT_SAMPLE = "report_based_on_sample"
STEPS = (SLIDE_BLOCK, BLOCK_SAMPLE, REPORT_SAMPLE)
STATUS_PRIORITY = {"needs_review": 0, "confirmed": 1, "conflict": 2}


def stable_id(*parts):
    name = json.dumps(parts, separators=(",", ":"), ensure_ascii=False)
    return str(uuid5(NAMESPACE_URL, "urn:pathology-case-graph:" + name))


class CaseGraphBuilder:
    def __init__(self, case_id):
        self.case_id = case_id
        self.nodes = {}
        self.edges = {}
        self.findings = {}
        self.diagnostics = {}
        self.report_records = defaultdict(list)
        self.report_handoffs = []
        self.proof = {}

    def node(self, kind, number, org, scope):
        if not all((number, org, scope)):
            return None
        node_id = stable_id(self.case_id, kind, org, scope, number)
        self.nodes.setdefault(node_id, {
            "id": node_id, "kind": kind, "number": number, "issuing_org": org, "scope": scope,
        })
        return node_id

    def edge(self, source, relation, target, status="confirmed", reason="explicit_correspondence",
             proofs=None):
        edge_id = stable_id(source, relation, target)
        records = proofs if proofs is not None else [self.proof]
        edge = self.edges.setdefault(edge_id, {
            "id": edge_id, "source": source, "relation": relation, "target": target,
            "status": status, "reason": reason, "evidence": [],
        })
        if status == "confirmed" and edge["status"] == "needs_review":
            edge["evidence"] = []
        if STATUS_PRIORITY[status] > STATUS_PRIORITY[edge["status"]]:
            edge.update(status=status, reason=reason)
        if status == "needs_review" and edge["status"] != status:
            return edge
        for record in records:
            if record not in edge["evidence"]:
                edge["evidence"].append(record)
        return edge

    def finding(self, anchor, relation, reason, *, target_hint=None, proofs=None):
        records = proofs if proofs is not None else [self.proof]
        key = stable_id(anchor, relation, reason, target_hint)
        item = self.findings.setdefault(key, {
            "id": key, "anchor": anchor, "relation": relation, "status": "needs_review",
            "reason": reason, "target_hint": target_hint, "evidence": [],
        })
        for record in records:
            if record not in item["evidence"]:
                item["evidence"].append(record)

    def consume(self, record, mapping):
        fields = normalize_fields(record, mapping)
        self.proof = evidence(record, fields)
        org = record.get("issuing_org", record["source_org"])
        scope, kind = record.get("scope"), record["kind"]
        if kind == "slide_label" and not scope:
            number = fields.get("slide_no", {}).get("value")
            slide = stable_id(self.case_id, kind, record["document_id"], number)
            self.nodes[slide] = {"id": slide, "kind": "slide", "number": number,
                                 "issuing_org": record.get("issuing_org"), "scope": None,
                                 "observations": [self.proof]}
            return
        if not scope or not fields:
            reason = "missing_issuing_scope" if not scope else "no_mapped_fields"
            self.diagnostics[digest(self.proof)] = {"reason": reason, "evidence": self.proof}
            return
        if kind != "slide_label" and record["locator"]["kind"] == "file":
            self.diagnostics[digest(self.proof)] = {
                "reason": "missing_page_or_row_locator", "evidence": self.proof,
            }
            return

        values = {field: data["value"] for field, data in fields.items()}
        if kind in ("slide_label", "slide_handoff"):
            self.add_slide(kind, values, org, scope)
        elif kind == "block_registry":
            block = self.node("block", values.get("block_no"), org, scope)
            sample = self.node("sample", values.get("sample_no"), org, scope)
            if block and sample:
                self.edge(block, BLOCK_SAMPLE, sample)
            elif block:
                self.finding(block, BLOCK_SAMPLE, "missing_sample_number")
        else:
            self.add_report(kind, values, org, scope)

    def add_slide(self, kind, values, org, scope):
        slide = self.node("slide", values.get("slide_no"), org, scope)
        if not slide:
            return
        if kind == "slide_label":
            observations = self.nodes[slide].setdefault("observations", [])
            if self.proof not in observations:
                observations.append(self.proof)
            return
        number = values.get("block_no")
        if not number:
            self.finding(slide, SLIDE_BLOCK, "missing_block_number")
            return
        block_org, block_scope = values.get("block_org"), values.get("block_scope")
        if not block_org or not block_scope:
            self.finding(slide, SLIDE_BLOCK, "missing_block_issuing_scope", target_hint=number)
        elif (block_org, block_scope) != (org, scope) and not values.get("transfer_ref"):
            block = self.node("block", number, block_org, block_scope)
            self.edge(slide, SLIDE_BLOCK, block, "needs_review", "missing_transfer_reference")
        else:
            block = self.node("block", number, block_org, block_scope)
            self.edge(slide, SLIDE_BLOCK, block)

    def add_report(self, kind, values, org, scope):
        report = self.node("report", values.get("report_no"), org, scope)
        sample = self.node("sample", values.get("sample_no"), org, scope)
        if not report or not sample:
            if sample:
                self.finding(sample, REPORT_SAMPLE, "missing_report_number")
            return
        key = (sample, values.get("report_item"))
        if kind == "pathology_report":
            self.edge(report, REPORT_SAMPLE, sample)
            if key[1]:
                self.report_records[key].append((report, self.proof))
        else:
            self.report_handoffs.append((key, report, self.proof))

    def resolve_reports(self):
        for key, handoff_report, handoff_proof in self.report_handoffs:
            sample, item = key
            records = self.report_records.get(key, [])
            if not records:
                reason = "missing_matching_report_item" if item else "missing_report_item_scope"
                existing = self.edges.get(stable_id(handoff_report, REPORT_SAMPLE, sample))
                if existing and existing["status"] == "confirmed":
                    self.finding(sample, REPORT_SAMPLE, reason,
                                 target_hint=self.nodes[handoff_report]["number"], proofs=[handoff_proof])
                else:
                    self.edge(handoff_report, REPORT_SAMPLE, sample, "needs_review", reason, [handoff_proof])
                continue
            exact = [proof for report, proof in records if report == handoff_report]
            if exact:
                self.edge(handoff_report, REPORT_SAMPLE, sample, proofs=[handoff_proof])
                continue
            proofs = [handoff_proof, *(proof for _, proof in records)]
            self.edge(handoff_report, REPORT_SAMPLE, sample, "conflict", "report_number_conflict", proofs)
            for actual_report, _ in records:
                self.edge(actual_report, REPORT_SAMPLE, sample, "conflict", "report_number_conflict", proofs)

    def resolve_parents(self):
        parents = defaultdict(list)
        for edge in self.edges.values():
            if edge["relation"] in (SLIDE_BLOCK, BLOCK_SAMPLE) and edge["status"] == "confirmed":
                parents[edge["source"], edge["relation"]].append(edge)
        for edges in parents.values():
            if len(edges) > 1:
                for edge in edges:
                    edge.update(status="conflict", reason="multiple_explicit_parents")

    def resolve_duplicate_report_items(self):
        for (sample, _), records in self.report_records.items():
            if len({report for report, _ in records}) > 1:
                proofs = [proof for _, proof in records]
                for report, _ in records:
                    self.edge(report, REPORT_SAMPLE, sample, "conflict", "report_number_conflict", proofs)


def build_graph(source, config):
    """Read a pinned case snapshot and an approved mapping, then return JSON-ready data."""
    versions = validate_source(source)
    mappings = load_mapping(config)
    builder = CaseGraphBuilder(source["case_id"])
    for record in source["records"]:
        key = (record["source_org"], record["template"])
        builder.consume(record, mappings.get(key, {}))
    builder.resolve_reports()
    builder.resolve_parents()
    builder.resolve_duplicate_report_items()
    return {
        "case_id": source["case_id"],
        "versions": {
            "graph_schema": SCHEMA_VERSION,
            "field_mapping": config["version"],
            "verification_rules": RULE_VERSION,
            "input_sha256": digest(source),
            "mapping_sha256": digest(config),
            "documents": [{"document_id": k, "version": v} for k, v in sorted(versions.items())],
        },
        "nodes": list(builder.nodes.values()),
        "edges": list(builder.edges.values()),
        "findings": list(builder.findings.values()),
        "diagnostics": list(builder.diagnostics.values()),
    }


def trace_slide(graph, slide_id):
    """Traverse verified edges only, returning known paths and any blocked step."""
    if not any(node["id"] == slide_id and node["kind"] == "slide" for node in graph["nodes"]):
        raise ValueError("slide_id 需要是图中一个已识别的切片节点 ID")
    adjacency, findings = defaultdict(list), defaultdict(list)
    for edge in graph["edges"]:
        relation = edge["relation"]
        anchor = edge["target"] if relation == REPORT_SAMPLE else edge["source"]
        adjacency[anchor, relation].append(edge)
    for item in graph["findings"]:
        findings[item["anchor"], item["relation"]].append(item)

    paths, breakpoints = [], []

    def walk(nodes, edge_ids, step):
        if step == len(STEPS):
            paths.append({"node_ids": nodes, "edge_ids": edge_ids})
            return
        relation = STEPS[step]
        key = (nodes[-1], relation)
        candidates = adjacency[key]
        confirmed = [edge for edge in candidates if edge["status"] == "confirmed"]
        blocked = [edge for edge in candidates if edge["status"] != "confirmed"]
        if not confirmed or blocked or findings[key]:
            breakpoints.append({
                "node_ids": nodes, "edge_ids": edge_ids, "relation": relation,
                "status": "conflict" if any(
                    item["status"] == "conflict" for item in [*blocked, *findings[key]]
                ) else "needs_review",
                "reason": "unverified_candidates" if blocked or findings[key] else "missing_evidence",
                "candidate_edge_ids": [edge["id"] for edge in blocked],
                "finding_ids": [item["id"] for item in findings[key]],
            })
        for edge in confirmed:
            next_node = edge["source"] if relation == REPORT_SAMPLE else edge["target"]
            walk([*nodes, next_node], [*edge_ids, edge["id"]], step + 1)

    walk([slide_id], [], 0)
    return {"start_node_id": slide_id, "report_paths": paths, "breakpoints": breakpoints}


def compare_graphs(before, after):
    """Compare results on the same extracted input with the schema and rules pinned."""
    before_versions, after_versions = before["versions"], after["versions"]
    input_key = "relay_input_sha256" if "relay_input_sha256" in before_versions else "input_sha256"
    for pinned in (input_key, "graph_schema", "verification_rules", "standard"):
        if before_versions.get(pinned) != after_versions.get(pinned):
            raise ValueError(f"无法隔离字段映射的影响，{pinned} 不一致")
    earlier = {edge["id"]: edge for edge in before["edges"]}
    later = {edge["id"]: edge for edge in after["edges"]}
    earlier_findings = {item["id"]: item for item in before.get("relay_findings", [])}
    later_findings = {item["id"]: item for item in after.get("relay_findings", [])}
    return {
        "before": before_versions,
        "after": after_versions,
        "added": [edge for key, edge in later.items() if key not in earlier],
        "removed": [edge for key, edge in earlier.items() if key not in later],
        "changed": [{"before": earlier[key], "after": edge}
                    for key, edge in later.items() if key in earlier and earlier[key] != edge],
        "added_findings": [item for key, item in later_findings.items() if key not in earlier_findings],
        "removed_findings": [item for key, item in earlier_findings.items() if key not in later_findings],
    }
