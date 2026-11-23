"""Adversarial source-evidence checks, not a performance or model test."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent / "research"))
from verify_rights_review_v91 import ROOT, verify


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.review = json.loads((ROOT / "reports_v3/asr_v91/source_review_corrected.json").read_text())

    def reject(self, change):
        verify(self.review)
        review = copy.deepcopy(self.review)
        change(review)
        with self.assertRaises(AssertionError):
            verify(review)

    def test_actual_review_and_mismatches(self):
        links = verify(self.review)
        self.assertEqual(sum(r["match"] for r in links), 4)
        self.assertEqual([r["target_index"] for r in links if r["match"] and not r["internal_record_date_conflict"]], [7, 14, 16])

    def test_quote_tamper(self):
        self.reject(lambda r: r["proofs"]["huihuang_dates"].update(quote="fabricated date"))

    def test_unknown_cannot_become_zero(self):
        self.reject(lambda r: r["events"][0]["fields"]["cash_per_share"].update(value="0"))

    def test_per_ten_unit_error(self):
        self.reject(lambda r: r["events"][6]["fields"]["cash_per_share"].update(value="0.08"))

    def test_conflict_cannot_be_hidden(self):
        self.reject(lambda r: r["events"][3].update(internal_conflict_proofs=[], issuer_record_date_unconflicted=True))

    def test_supplier_date_cannot_replace_source(self):
        self.reject(lambda r: r["events"][4]["fields"]["ex_date"].update(value="2016-06-06"))

    def test_document_identity_cannot_change(self):
        self.reject(lambda r: r["events"][0].update(symbol="sh600200"))

    def test_source_review_cannot_certify_account(self):
        self.reject(lambda r: r["events"][2].update(net_simulation_ready=True))


if __name__ == "__main__":
    unittest.main()
