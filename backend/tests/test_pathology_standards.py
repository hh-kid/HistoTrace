import unittest

from app.pathology_standards import STANDARDS, checked_standards, standards_query


class PathologyStandardsTest(unittest.TestCase):
    def test_citation_requires_matching_retrieval_and_applicability(self):
        _, applicable = standards_query({}, "review_originals")
        report = STANDARDS["FHIR-REPORT"]
        good = ("FHIR-REPORT.md", report["url"], "a1")
        self.assertEqual(checked_standards("FHIR-REPORT", {good}, applicable), [report])
        self.assertEqual(checked_standards("[[a1]]", {good}, applicable), [report])
        self.assertEqual(checked_standards("FHIR-REPORT", set(), applicable), [])
        self.assertEqual(checked_standards("FHIR-REPORT", {("FHIR-REPORT.md", "https://example.org", "a1")}, applicable), [])
        self.assertEqual(checked_standards("FHIR-ISSUER",
                                           {("FHIR-ISSUER.md", STANDARDS["FHIR-ISSUER"]["url"], "a1")}, applicable), [])

    def test_label_gap_routes_to_label_standards(self):
        graph = {"supplement": {"requested": [{"role": "label"}]}}
        query, applicable = standards_query(graph, "verify_missing_evidence")
        self.assertIn("OCR", query)
        self.assertEqual(applicable, {"DICOM-LABEL", "DICOM-ID"})
