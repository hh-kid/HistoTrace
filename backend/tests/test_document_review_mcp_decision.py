import unittest
from unittest.mock import patch

from app.document_review_mcp import validate_decision


class DocumentReviewMcpDecisionTest(unittest.TestCase):
    def setUp(self):
        self.expected = {
            "status": "conflict",
            "reason": "slide_values_disagree",
            "basis_refs": ["R4"],
            "receipts": {"R4": "receipt-4"},
            "validation_scope": "source_documents",
        }

    def test_accepts_decision_matching_ticket_contract(self):
        with patch("app.document_review_mcp.read_evidence", return_value={
            "status": "ok", "decision_contract": self.expected,
        }):
            result = validate_decision("ticket", self.expected.copy())

        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["mismatch_fields"], [])

    def test_rejects_wrong_status_and_forged_receipt(self):
        candidate = {
            **self.expected,
            "status": "verified",
            "receipts": {"R4": "forged"},
        }
        with patch("app.document_review_mcp.read_evidence", return_value={
            "status": "ok", "decision_contract": self.expected,
        }):
            result = validate_decision("ticket", candidate)

        self.assertFalse(result["accepted"])
        self.assertEqual(result["mismatch_fields"], ["receipts", "status"])

    def test_does_not_validate_expired_or_revoked_ticket(self):
        failure = {"status": "evidence_unavailable"}
        with patch("app.document_review_mcp.read_evidence", return_value=failure):
            self.assertEqual(validate_decision("ticket", self.expected), failure)


if __name__ == "__main__":
    unittest.main()
