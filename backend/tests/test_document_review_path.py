import unittest

from app.document_review_path import review_path


class ReviewPathTest(unittest.TestCase):
    def test_manifest_preserves_internal_fixture_scope_and_source_provenance(self):
        result = {
            "sources": [{
                "role": "handover", "version": 1, "analysis_status": "completed",
                "source_provenance": "internal_generated",
                "extraction_provenance": "internal_fixture_fields_not_ocr",
            }],
            "relations": [],
            "reason": "handover_missing",
            "verification_status": "insufficient_evidence",
            "incomplete_sources": [],
            "validation_scope": "internal_test",
        }

        outbound, _, _ = review_path(result)

        self.assertEqual(outbound["manifest"]["validation_scope"], "internal_test")
        source = next(item for item in outbound["manifest"]["sources"] if item["role"] == "handover")
        self.assertEqual(source["source_provenance"], "internal_generated")
        self.assertEqual(source["extraction_provenance"], "internal_fixture_fields_not_ocr")

    def test_mcp_exposes_comparison_inputs_without_original_values_or_outcomes(self):
        result = {
            "sources": [
                {"role": role, "version": version, "analysis_status": "completed"}
                for role, version in (("report", 1), ("handover", 2), ("label", 1))
            ],
            "relations": [
                {"field": "pathology_id", "verification_status": "verified", "evidence": [
                    {"role": role, "value": "LOCAL-314", "locator": {"kind": kind}}
                    for role, kind in (("report", "pdf_page"), ("handover", "table_row"))
                ]},
                {"field": "slide_id", "verification_status": "needs_review", "evidence": [
                    {"role": "handover", "value": "SLIDE-314", "locator": {"kind": "table_row"}},
                    {"role": "label", "value": "SLIDE-314", "locator": {"kind": "file"}, "confidence": 0.4},
                ]},
            ],
            "reason": "low_confidence_label_ocr",
            "verification_status": "needs_review",
            "incomplete_sources": [],
        }
        outbound, local, basis = review_path(result)
        self.assertEqual(basis, ["R4"])
        self.assertNotIn("LOCAL-314", str(outbound))
        self.assertNotIn("SLIDE-314", str(outbound))
        self.assertNotIn("needs_review", str(outbound))
        pathology_left, pathology_right = outbound["operands"]["R2"]["sides"]
        self.assertEqual(pathology_left["values"][0]["value_ref"], pathology_right["values"][0]["value_ref"])
        self.assertTrue(outbound["operands"]["R4"]["sides"][1]["values"][0]["low_ocr"])
        self.assertEqual(outbound["operands"]["R4"]["receipt"], outbound["receipts"]["R4"])
        self.assertEqual(local["relations"][3]["evidence"][0]["ref"], "R4-E1")
