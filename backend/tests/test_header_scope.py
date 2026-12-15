import unittest
from pathology_kg.ontology_builder import rank_header_mapping

class HeaderScopeTest(unittest.TestCase):
    def test_noncurrent_headers_are_not_suggested(self):
        for header in ("接收病理编号（历史）", "既往复核切片号", "Previous receiving accession", "上次复审流水"):
            with self.subTest(header=header):
                outcome = rank_header_mapping(header, [], row_support=2, header_frequency=3)
                self.assertEqual(outcome["decision"], "abstain")
                self.assertEqual(outcome["decision_reason"], "historical_scope")

    def test_current_review_serial_is_a_candidate(self):
        for header in ("本轮复审流水号", "本次复审流水"):
            with self.subTest(header=header):
                outcome = rank_header_mapping(header, [], row_support=1, header_frequency=1)
                self.assertEqual(outcome["decision"], "human_review")
                self.assertEqual(outcome["ranked_candidates"][0]["field"], "receiving_accession")
                self.assertTrue(outcome["requires_human_review"])

