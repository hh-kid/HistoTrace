import unittest
from copy import deepcopy
from uuid import UUID

from app.document_review_path import graph_review_snapshot
from app.case_extractions import mapping_impact
from app.graph_supplement import confirmed_cross_hospital_paths
from pathology_kg import compare_graphs
from pathology_kg.handover import (
    LEGACY_PROFILE, ReviewedMapping, capture_handover_rows, inferred_header_field, structural_header_field,
)
from pathology_kg.relay import build_relay_graph


def candidate(value, text=None, box=None):
    return {"candidates": [{"value": value, "page": 1, "extraction_status": "evidence_checked",
                            "evidence_text": text, "confidence": 0.99, "bbox": box}]}


def asset(number, role, fields=None, rows=None):
    return {"role": role, "document_id": str(UUID(int=number)), "version": 1, "source_org": "原院",
            "analysis": {"status": "completed", "fields": fields or {}, "kg_handover_rows": rows or []}}


def handover_rows(*data, receiving_header="接收病理号", mapping=None):
    values = [("来源机构", "原病理号", "原蜡块号", "接收机构", receiving_header, "接收切片号", "交接单号"), *data]
    blocks = [
        {"sheet": "明细", "cell_range": f"{chr(65 + col)}{row}", "text": value}
        for row, cells in enumerate(values, 1) for col, value in enumerate(cells) if value
    ]
    return capture_handover_rows(blocks, mapping)


class CaseGraphTest(unittest.TestCase):
    transfer = ("原院", "A-104", "B2", "接收院", "R-22", "S-17", "T-31")

    def setUp(self):
        identity = {"institution": candidate("原院"), "pathology_id": candidate("A-104")}
        self.report = asset(1, "report", {**identity, "sample_id": candidate("S1")})
        self.requisition = asset(2, "requisition", {**identity, "sample_id": candidate("S1"),
                                 "block_id": candidate("B2", "样本 S1 对应蜡块 B2")})
        self.label = asset(3, "label", {"institution": candidate("接收院"), "pathology_id": candidate("R-22"),
                                       "slide_id": candidate("S-17", box=[0.5, 0.2, 0.15, 0.08])})

    def build(self, rows, mapping=None):
        handover = asset(4, "handover", rows=rows)
        return build_relay_graph(str(UUID(int=100)), [self.report, self.requisition, handover, self.label],
                                 {"verification_status": "needs_review"}, mapping)

    def test_cross_issuer_chain_has_both_originals_and_label_box(self):
        graph = self.build(handover_rows(self.transfer))
        path = graph["traces"][0]["report_paths"][0]
        self.assertEqual(confirmed_cross_hospital_paths(graph), [path])
        node = {item["id"]: item for item in graph["nodes"]}
        self.assertEqual([node[key]["kind"] for key in path["node_ids"]], ["slide", "block", "sample", "report"])
        edge = next(edge for edge in graph["edges"] if edge["id"] == path["edge_ids"][0])
        handover, label = edge["evidence"]
        self.assertEqual(handover["ref"]["locator"], {"kind": "table_row", "sheet": "明细", "row": 2})
        self.assertEqual(handover["fields"]["transfer_ref"]["raw"], "T-31")
        self.assertEqual(label["ref"]["document_id"], self.label["document_id"])
        self.assertEqual(label["field_evidence"]["slide_id"][0]["bbox_xywh_normalized"], [0.5, 0.2, 0.15, 0.08])

    def test_transfer_between_accession_numbers_in_same_hospital_is_not_cross_hospital(self):
        self.label["analysis"]["fields"]["institution"] = candidate("原院病理科")
        graph = self.build(handover_rows((*self.transfer[:3], "原院", *self.transfer[4:])))
        self.assertTrue(graph["traces"][0]["report_paths"])
        self.assertEqual(confirmed_cross_hospital_paths(graph), [])

    def test_same_number_with_missing_receiving_accession_stays_unlinked(self):
        self.label["analysis"]["fields"].pop("pathology_id")
        graph = self.build(handover_rows(self.transfer))
        trace = graph["traces"][0]
        self.assertEqual(trace["report_paths"], [])
        self.assertEqual(trace["breakpoints"][0]["finding_ids"], [graph["relay_findings"][0]["id"]])

    def test_competing_origins_block_the_path(self):
        graph = self.build(handover_rows(self.transfer, ("原院", "A-104", "B9", *self.transfer[3:])))
        self.assertEqual(graph["traces"][0]["report_paths"], [])
        self.assertEqual(graph["traces"][0]["breakpoints"][0]["status"], "conflict")

    def test_unreadable_label_retains_a_node_linked_to_original(self):
        self.label["analysis"]["fields"].pop("slide_id")
        graph = self.build(handover_rows(self.transfer))
        slide = next(node for node in graph["nodes"] if node["kind"] == "slide")
        self.assertIsNone(slide["number"])
        self.assertEqual(slide["observations"][0]["ref"]["document_id"], self.label["document_id"])
        self.assertEqual(graph["traces"][0]["report_paths"], [])

    def test_mapping_diff_pins_extraction_and_reports_only_new_link(self):
        rows = handover_rows(self.transfer)
        old, new = self.build(rows, ReviewedMapping(LEGACY_PROFILE)), self.build(rows)
        diff = compare_graphs(old, new)
        self.assertEqual([edge["relation"] for edge in diff["added"]], ["slide_from_block"])
        changed = deepcopy(new)
        changed["versions"]["relay_input_sha256"] = "different"
        with self.assertRaises(ValueError):
            compare_graphs(old, changed)

    def test_reviewed_template_alias_changes_graph_without_changing_extractions(self):
        mapping = ReviewedMapping("reviewed/1", {"接收方登记号": {
            "field": "receiving_accession", "reference": "科室交接模板 §2", "reviewed_by": "审核员",
        }})
        rows = handover_rows(self.transfer, receiving_header="接收方登记号")
        old, new = self.build(rows), self.build(rows, mapping)
        self.assertEqual(old["mapping_candidates"][0]["status"], "proposed")
        self.assertEqual(old["mapping_candidates"][0]["evidence"][0]["locator"]["row"], 1)
        self.assertEqual(old["traces"][0]["report_paths"], [])
        self.assertEqual(len(new["traces"][0]["report_paths"]), 1)
        self.assertEqual(new["mapping_candidates"][0]["status"], "approved")
        self.assertEqual(len(compare_graphs(old, new)["added"]), 1)

    def test_unseen_header_proposes_standard_alignment_before_review(self):
        rows = handover_rows(self.transfer, receiving_header="受理病理编号")
        graph = self.build(rows)
        proposal = graph["mapping_candidates"][0]
        self.assertEqual(proposal["reason"], "header_role_and_subject_match")
        self.assertEqual(proposal["suggested_field"], "receiving_accession")
        self.assertEqual(proposal["standard"]["element"], "Specimen.accessionIdentifier")
        self.assertEqual(graph["traces"][0]["report_paths"], [])

    def test_ambiguous_english_block_header_requires_paraffin_context(self):
        self.assertIsNone(inferred_header_field("block#"))
        self.assertEqual(inferred_header_field("block#", "Tissue Preparation / Paraffin"), "origin_block")
        self.assertIsNone(inferred_header_field("block#", "Tissue Preparation / Frozen"))
        self.assertIsNone(inferred_header_field("Pathology No", "Consultation Requisition"))

    def test_temporal_scope_blocks_historical_identifiers_and_recognizes_current_review_ids(self):
        self.assertIsNone(inferred_header_field("接收病理编号（历史）"))
        self.assertIsNone(inferred_header_field("复核切片号（历史）"))
        self.assertIsNone(inferred_header_field("Previous review accession number"))
        self.assertEqual(inferred_header_field("本次复审流水"), "receiving_accession")
        self.assertEqual(inferred_header_field("二阅流水代码"), "receiving_accession")
        self.assertEqual(structural_header_field("接收病理编号（历史）"), "receiving_accession")

    def test_contextual_header_candidate_preserves_context_and_does_not_auto_link(self):
        headers = ["来源机构", "原病理号", "接收机构", "接收病理号", "接收切片号", "交接单号", "block#"]
        values = ["原院", "A-104", "接收院", "R-22", "S-17", "T-31", "B2"]
        blocks = [
            {"sheet": "明细", "cell_range": f"{chr(65 + column)}{row}", "text": value,
             **({"context": "Tissue Preparation / Paraffin"} if row == 1 and column == 6 else {})}
            for row, cells in enumerate((headers, values), 1)
            for column, value in enumerate(cells)
        ]
        rows = capture_handover_rows(blocks)
        graph = self.build(rows)
        candidate, = [item for item in graph["mapping_candidates"] if item["header"] == "block#"]
        self.assertEqual(candidate["status"], "proposed")
        self.assertEqual(candidate["suggested_field"], "origin_block")
        self.assertEqual(candidate["evidence"][0]["context"], "Tissue Preparation / Paraffin")
        self.assertEqual(len(graph["traces"][0]["report_paths"]), 0)

    def test_xlsx_parser_passes_structural_context_to_ontology_candidates(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path

        from openpyxl import Workbook

        from pathology_kg.handover import proposed_handover_mappings
        from pathology_relay.parser.table_parser import parse_workbook

        with TemporaryDirectory() as directory:
            path = Path(directory) / "handover.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "交接记录"
            headers = ["来源机构", "原病理号", "原蜡块号", "接收机构", "接收病理号", "接收切片号", "交接单号"]
            values = ["原院", "A-104", "B2", "接收院", "R-22", "S-17", "T-31"]
            sheet["G1"] = "Paraffin"
            for column, value in enumerate((*headers[:2], *headers[3:], "block#"), 1):
                sheet.cell(2, column, value)
            for column, value in enumerate((*values[:2], *values[3:], values[2]), 1):
                sheet.cell(3, column, value)
            workbook.save(path)

            blocks = parse_workbook(path)["blocks"]
            kg_rows = capture_handover_rows(blocks)
            candidate, = proposed_handover_mappings(kg_rows, {"document_id": "handover"}, ReviewedMapping())

        self.assertEqual(candidate["suggested_field"], "origin_block")
        self.assertEqual(candidate["reason"], "header_context_match")
        self.assertEqual(candidate["evidence"][0]["context"], "Paraffin")
        self.assertEqual(candidate["evidence"][0]["context_evidence"][0]["cell_range"], "G1")

    def test_conflicting_unreviewed_alias_prevents_path_confirmation(self):
        headers = ("来源机构", "原病理号", "原蜡块号", "接收机构", "接收病理号",
                   "接收切片号", "交接单号", "接诊登记编号")
        for extra, expected_paths in (("R-99", 0), ("R-22", 1)):
            with self.subTest(unreviewed_accession=extra):
                blocks = [
                    {"sheet": "明细", "cell_range": f"{chr(65 + column)}{row}", "text": value}
                    for row, cells in enumerate((headers, (*self.transfer, extra)), 1)
                    for column, value in enumerate(cells)
                ]
                graph = self.build(capture_handover_rows(blocks))
                self.assertEqual(graph["mapping_candidates"][0]["status"], "proposed")
                self.assertEqual(len(confirmed_cross_hospital_paths(graph)), expected_paths)
                if not expected_paths:
                    self.assertEqual(graph["relay_findings"][0]["reason"], "cross_handover_alias_conflict")

    def test_mapping_update_recovers_only_a_supported_cross_hospital_path(self):
        header = "受理病理编号(院内)"
        reviewed = ReviewedMapping("reviewed/1", {header: {
            "field": "receiving_accession", "reference": "合成模板 F7", "reviewed_by": "审核员",
        }})
        for label_confidence, conflicting, expected_action, expected_paths in (
            (0.99, False, "review_originals", 1),
            (0.40, False, "verify_missing_evidence", 0),
            (0.99, True, "resolve_conflict", 0),
        ):
            with self.subTest(label_confidence=label_confidence, conflicting=conflicting):
                self.label["analysis"]["fields"]["slide_id"]["candidates"][0]["confidence"] = label_confidence
                entries = [self.transfer]
                if conflicting:
                    entries.append(("原院", "A-104", "B9", *self.transfer[3:]))
                rows = handover_rows(*entries, receiving_header=header)
                before = self.build(rows)
                after = self.build(rows, reviewed)
                impact = mapping_impact(before, after)
                self.assertEqual(impact["before_action"], "verify_missing_evidence")
                self.assertEqual(impact["after_action"], expected_action)
                self.assertEqual(impact["after_path_count"], expected_paths)
                self.assertEqual(len(impact["added"]), expected_paths)
                _, expected, _ = graph_review_snapshot(after)
                self.assertEqual(expected["action"], expected_action)

    def test_mcp_topology_contains_no_original_identifiers(self):
        graph = self.build(handover_rows(self.transfer))
        outbound, expected, local = graph_review_snapshot(graph)
        self.assertEqual(len(expected["report_paths"][0]), 3)
        self.assertEqual(expected["receipt"], outbound["receipt"])
        for value in ("A-104", "S-17", "R-22", "接收院", self.label["document_id"]):
            self.assertNotIn(value, str(outbound))
        self.assertEqual(len(local["edge_refs"]), 3)
