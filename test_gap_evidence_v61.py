import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('gap_audit', Path(__file__).parent/'research/verify_gap_catalog_v61.py')
a = importlib.util.module_from_spec(spec); spec.loader.exec_module(a)


class BoundedEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.evidence = dict(symbol='sz002308', start_date='2024-05-06', confirmed_through_inclusive='2024-06-14', resume_date=None)

    def test_both_confirmed_boundaries_included(self):
        for day in ['2024-05-06', '2024-05-07', '2024-06-14']:
            self.assertTrue(a.bounded_contains('sz002308', day, self.evidence))

    def test_before_start_and_after_confirmation_unknown(self):
        for day in ['2024-05-05', '2024-06-15', '2025-01-02']:
            self.assertFalse(a.bounded_contains('sz002308', day, self.evidence))

    def test_other_security_never_covered(self):
        self.assertFalse(a.bounded_contains('sh600321', '2024-06-04', self.evidence))

    def test_unknown_confirmation_is_not_infinite(self):
        self.evidence['confirmed_through_inclusive'] = None
        self.assertFalse(a.bounded_contains('sz002308', '2024-05-07', self.evidence))


if __name__ == '__main__':
    unittest.main()
