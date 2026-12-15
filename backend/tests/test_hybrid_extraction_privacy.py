import unittest

from pathology_relay.extraction.hybrid import extract_hybrid


class HybridExtractionPrivacyTest(unittest.TestCase):
    def test_image_rules_extract_locally_without_sending_identifiers_to_model(self):
        class ClientSpy:
            model = "test-model"
            host = "example.invalid"
            configured = True

            def complete_structured(self, *_args, **_kwargs):
                raise AssertionError("image label text must not be sent to an LLM")

        parsed = {
            "asset_type": "image",
            "blocks": [
                {
                    "block_id": "p1-b0000",
                    "page": 1,
                    "text": "Patient's name: John Smith",
                    "bbox": [0.1, 0.1, 0.3, 0.04],
                    "source": "ocr",
                    "confidence": 0.98,
                },
                {
                    "block_id": "p1-b0001",
                    "page": 1,
                    "text": "Pathology No.: AB-12345",
                    "bbox": [0.1, 0.2, 0.4, 0.04],
                    "source": "ocr",
                    "confidence": 0.97,
                },
            ],
        }

        result = extract_hybrid(parsed, client=ClientSpy())

        self.assertFalse(result["privacy"]["external_transfer_allowed"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["llm_status"], "not_run")
        candidate = result["fields"]["pathology_id"]["candidates"][0]
        self.assertEqual(candidate["value"], "AB-12345")
        self.assertEqual(candidate["extraction_status"], "evidence_checked")


if __name__ == "__main__":
    unittest.main()
