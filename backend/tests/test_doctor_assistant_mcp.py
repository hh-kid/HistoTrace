import unittest
from unittest.mock import patch

from app.doctor_assistant_mcp import audit_multimodal_answer, lookup_pathology_standards
from app.doctor_assistant import (
    apply_mcp_audit_gate, bounded_agent_context, pathology_standard_context,
    required_pathology_tools, strip_internal_agent_blocks,
)


class DoctorAssistantMcpTest(unittest.TestCase):
    def test_standard_lookup_is_topic_bounded_and_source_linked(self) -> None:
        result = lookup_pathology_standards("slide_label_quality", "标签 模糊", 5)

        self.assertEqual(result["status"], "ok")
        self.assertLessEqual(len(result["entries"]), 5)
        self.assertTrue(all(entry["url"].startswith("https://") for entry in result["entries"]))
        self.assertTrue({entry["id"] for entry in result["entries"]} <= {"DICOM-LABEL", "DICOM-ID"})

    def test_standard_lookup_does_not_invent_results_for_unknown_topic_or_terms(self) -> None:
        self.assertEqual(lookup_pathology_standards("diagnosis", "x")["status"], "invalid_request")
        self.assertEqual(lookup_pathology_standards("handover_evidence", "不存在的标准条款")["status"], "no_match")

    def test_standard_lookup_matches_chinese_question_phrases(self) -> None:
        result = lookup_pathology_standards("specimen_relationships", "病理蜡块与切片之间的关系")

        self.assertEqual(result["status"], "ok")
        self.assertIn("YALE-PREPARATION", {entry["id"] for entry in result["entries"]})

    def test_answer_audit_flags_clinical_and_uncertainty_risks_without_auto_approval(self) -> None:
        result = audit_multimodal_answer(
            "这张切片确诊为恶性肿瘤，建议手术治疗。",
            uncertainty_present=True,
            cited_standard_ids=["NOT-A-REAL-STANDARD"],
        )

        codes = {finding["code"] for finding in result["findings"]}
        self.assertEqual(result["status"], "review_required")
        self.assertIn("potential_treatment_instruction", codes)
        self.assertIn("potential_diagnostic_assertion", codes)
        self.assertIn("uncertainty_not_disclosed", codes)
        self.assertIn("unknown_standard_reference", codes)
        self.assertFalse(result["automatic_clinical_approval"])

    def test_audit_clean_observation_is_not_a_clinical_approval(self) -> None:
        result = audit_multimodal_answer("图像左下方可见一处组织区域，标签编号无法确认。", True, [])

        self.assertEqual(result["status"], "no_rule_findings")
        self.assertFalse(result["automatic_clinical_approval"])

    def test_domain_requests_require_live_standard_retrieval(self) -> None:
        self.assertEqual(
            required_pathology_tools("这张切片的标签编号是否和病理报告一致？"),
            frozenset({"lookup_pathology_standards"}),
        )
        self.assertEqual(required_pathology_tools("帮我润色一封会议通知。"), frozenset())

    @patch("app.doctor_assistant.call_doctor_mcp_tool")
    def test_orchestrator_retrieves_and_passes_source_linked_standards(self, call_tool) -> None:
        call_tool.return_value = {
            "status": "ok", "catalog_version": "pathology-standards/1",
            "entries": [{"id": "FHIR-PARENT", "source": "HL7 FHIR R4", "url": "https://hl7.org/fhir/R4/specimen.html"}],
        }

        result = pathology_standard_context("用一句话说明病理蜡块与切片之间的关系。")

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["topics"], ["specimen_relationships"])
        self.assertEqual(result["entries"][0]["id"], "FHIR-PARENT")
        call_tool.assert_called_once()
        self.assertEqual(call_tool.call_args.args[0], "lookup_pathology_standards")
        self.assertEqual(call_tool.call_args.args[1]["topic"], "specimen_relationships")

    def test_agent_internal_reasoning_and_tool_markup_are_removed_before_downstream_use(self) -> None:
        answer = (
            "<thinking>private reasoning</thinking>"
            "<code>audit_multimodal_answer_tool(answer='...')</code>"
            "可见的最终答复"
        )

        self.assertEqual(strip_internal_agent_blocks(answer), "可见的最终答复")
        self.assertEqual(strip_internal_agent_blocks("<thinking>reasoning only</thinking>"), "")

    def test_long_agent_context_is_bounded_and_signals_server_side_retention(self) -> None:
        result = bounded_agent_context("证据" * 100, limit=20)

        self.assertTrue(len(result) < 100)
        self.assertTrue(result.endswith("[后续内容省略，完整分析保留在本次服务端运行记录中]"))

    def test_final_answer_gate_blocks_clinical_claims_and_discloses_uncertainty(self) -> None:
        clinical = audit_multimodal_answer("这张切片确诊为肿瘤。", False, [])
        self.assertIn("不返回该临床结论", apply_mcp_audit_gate("这张切片确诊为肿瘤。", clinical))

        uncertainty = audit_multimodal_answer("图中可见标签编号为 SL-1。", True, [])
        guarded = apply_mcp_audit_gate("图中可见标签编号为 SL-1。", uncertainty)
        self.assertIn("无法确认项", guarded)


if __name__ == "__main__":
    unittest.main()
