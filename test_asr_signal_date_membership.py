import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from research.audit_signal_date_membership import membership


class HistoricalMembershipTests(unittest.TestCase):
    def parse(self, rows, error_code='0'):
        day = '2013-01-18'
        with TemporaryDirectory() as directory:
            snapshot = Path(directory) / f'{day}.json'
            snapshot.write_text(json.dumps(dict(
                date=day, error_code=error_code,
                fields=['code', 'tradeStatus', 'code_name'], rows=rows,
            )))
            return membership(snapshot, day)

    def test_success_code_on_full_page_requires_a_fresh_capture(self):
        rows = [[f'sh.{600000 + index}', '1', ''] for index in range(2000)]
        with self.assertRaisesRegex(ValueError, 'Unconfirmed final BaoStock page'):
            self.parse(rows)

    def test_observed_status_survives_main_board_filter(self):
        rows = [['sh.600000', '1', ''], ['sz.000001', '0', ''], ['sz.300001', '1', '']]
        self.assertEqual(self.parse(rows), {'sh600000': '1', 'sz000001': '0'})

    def test_provider_error_cannot_certify_partial_membership(self):
        with self.assertRaisesRegex(ValueError, 'invalid historical membership'):
            self.parse([['sh.600000', '1', '']], error_code='10001001')
