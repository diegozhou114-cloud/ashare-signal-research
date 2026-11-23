import json
from pathlib import Path
import tempfile
import unittest

from research.verify_gap_documents_v62 import ordered_receipts


class ReceiptAuditTests(unittest.TestCase):
    def test_four_digit_receipts_keep_numeric_order(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            for index in reversed(range(1002)):
                (directory/f'http{index:03d}.json').write_text(json.dumps(dict(index=index)))
            self.assertEqual([r['index'] for r in ordered_receipts(directory)], list(range(1002)))

    def test_missing_or_duplicate_receipts_are_still_rejected(self):
        for indices in ([0, 2], [0, 0]):
            with self.subTest(indices=indices), tempfile.TemporaryDirectory() as name:
                directory = Path(name)
                for position, index in enumerate(indices):
                    (directory/f'http{position:03d}.json').write_text(json.dumps(dict(index=index)))
                with self.assertRaisesRegex(ValueError, 'Missing or duplicate'):
                    ordered_receipts(directory)

    def test_noninteger_receipt_index_is_rejected(self):
        with tempfile.TemporaryDirectory() as name:
            directory = Path(name)
            (directory/'http000.json').write_text(json.dumps(dict(index=False)))
            with self.assertRaisesRegex(ValueError, 'Invalid'):
                ordered_receipts(directory)


if __name__ == '__main__':
    unittest.main()
