"""Serialization repair tests; original ten tests remain sealed and are not rerun."""
import unittest

from asr_archive_capability_v70_midnight import canonical_daily_date


class MidnightSerializationTests(unittest.TestCase):
    def test_plain_and_exact_midnight_serializations(self):
        for value in ['2010-01-04','2010-01-04T00:00:00.000','2010-01-04 00:00:00']:
            self.assertEqual(canonical_daily_date(value),'2010-01-04')

    def test_intraday_and_nonzero_fraction_rejected(self):
        for value in ['2010-01-04T09:30:00','2010-01-04T00:00:00.001']:
            with self.assertRaises(ValueError): canonical_daily_date(value)

    def test_timezone_or_reduced_precision_rejected(self):
        for value in ['2010-01-04T00:00:00Z','2010-01-04T00:00']:
            with self.assertRaises(ValueError): canonical_daily_date(value)

    def test_invalid_and_noncanonical_date_rejected(self):
        for value in ['2010-02-30T00:00:00.000','20100104','2010-1-4']:
            with self.assertRaises(ValueError): canonical_daily_date(value)


if __name__ == '__main__':
    unittest.main()
