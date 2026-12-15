import unittest

from pathology_kg.relay import observations, verified_fields
from pathology_kg.handover import capture_handover_rows, handover_comparison_fields, HEADERS
from pathology_relay.extraction.rules import extract_rules
from pathology_relay.extraction.semantic import apply_semantics
from pathology_relay.linkage.case_chain import link_documents
from app.document_review_advice import document_review_advice


def asset(role: str, **fields: str) -> dict:
    return {
        "role": role,
        "fields": {
            name: {"candidates": [{"value": value, "extraction_status": "evidence_checked", "confidence": 0.9}]}
            for name, value in fields.items()
        },
    }


class DocumentVerificationTest(unittest.TestCase):
    def test_internal_handover_fixture_is_not_presented_as_real_cross_hospital_confirmation(self) -> None:
        sources = {
            "report": {"source_provenance": "gdc_public_original"},
            "handover": {"source_provenance": "internal_generated"},
        }
        result = {"graph_verification": "cross_hospital_confirmed"}
        graph = {"supplement": None}

        advice = document_review_advice(result, sources, [], graph)

        self.assertEqual(advice["title"], "内部测试链路通过")
        self.assertIn("不证明真实医院间的交接关系", advice["action"])

    def test_cross_hospital_spreadsheet_compares_original_and_receiving_columns(self) -> None:
        headers = ["来源机构", "原病理号", "原蜡块号", "接收机构", "接收病理号", "接收切片号", "交接单号"]
        values = ["原院", "OR-10", "B2", "接收院", "RE-20", "SL-1", "TR-30"]
        rows = capture_handover_rows([
            {"sheet": "交接清单", "cell_range": f"{chr(65 + col)}{row}", "text": value}
            for row, texts in [(7, headers), (8, values)]
            for col, value in enumerate(texts)
        ])
        fields = handover_comparison_fields(rows, HEADERS)
        result = link_documents([
            asset("report", institution="原院", pathology_id="OR-10"),
            asset("requisition", block_id="B2"),
            {"role": "handover", "fields": fields},
            asset("label", slide_id="SL-1"),
        ])
        self.assertEqual(result["verification_status"], "verified")
        accession, = fields["pathology_id"]["candidates"]
        self.assertEqual((accession["value"], accession["cell_range"]), ("OR-10", "B8"))

    def test_split_ocr_label_keeps_value_box_and_weakest_confidence(self) -> None:
        def ocr(block_id, text, x, y, confidence, page=1):
            return dict(block_id=block_id, text=text, bbox=[x, y, .1, .05],
                        confidence=confidence, page=page, source="ocr")

        blocks = [
            ocr("label", "切片号：", .1, .1, .5),
            ocr("value", "SL-1", .25, .1, .97),
            ocr("other-page", "SL-2", .21, .1, .99, page=2),
            ocr("other-row", "SL-3", .21, .2, .99),
        ]
        fields = apply_semantics(extract_rules(blocks)["fields"], blocks)
        candidate, = fields["slide_id"]["candidates"]
        self.assertEqual(candidate["value"], "SL-1")
        self.assertEqual(candidate["bbox"], blocks[1]["bbox"])
        self.assertEqual(candidate["block_ids"], ["value", "label"])
        self.assertEqual(candidate["confidence"], .5)
        label = dict(role="label", document_id="label", version=1, analysis={"fields": fields})
        self.assertNotIn("slide_id", verified_fields(observations(label), "label"))
        result = link_documents([
            {"role": "label", "fields": fields}, asset("handover", slide_id="SL-1")
        ])
        relation, = result["relations"]
        self.assertEqual(relation["reason"], "low_confidence_label_ocr")
        self.assertFalse(result["auto_confirm"])

    def test_automatic_confirmation_requires_all_links(self) -> None:
        report = asset("report", institution="Hospital A", pathology_id="A-104")
        handover = asset("handover", institution="Hospital A", pathology_id="A-104", block_id="B2", slide_id="R-17")
        label = asset("label", slide_id="R-17")
        for requisition, current_label, expected in [
            (asset("requisition", block_id="B2"), label, ("verified", None, True)),
            (asset("requisition", block_id="B8"), label, ("conflict", "block_values_disagree", False)),
            (None, label, ("insufficient_evidence", "requisition_missing", False)),
            (asset("requisition", block_id="B2"), asset("label", slide_id="R-18"),
             ("conflict", "slide_values_disagree", False)),
        ]:
            with self.subTest(expected=expected):
                sources = [report, handover, current_label]
                if requisition:
                    sources.append(requisition)
                result = link_documents(sources)
                self.assertEqual((result["verification_status"], result["reason"], result["auto_confirm"]), expected)
