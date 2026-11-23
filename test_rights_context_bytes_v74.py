"""A text-mode read can change CR bytes;source integrity must use raw bytes."""
from pathlib import Path
import tempfile
import unittest
from research.verify_rights_context_bytes_v74 import extracted_bytes_equal


class ExtractedByteBoundaries(unittest.TestCase):
    def test_carriage_return_preserved_even_when_read_text_translates_it(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'page.txt';original='甲\r乙\r\n丙\n'
            path.write_bytes(original.encode())
            self.assertNotEqual(path.read_text(),original)
            self.assertTrue(extracted_bytes_equal(path,original))

    def test_normalized_or_changed_bytes_fail_integrity(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'page.txt';path.write_bytes('甲\n乙'.encode())
            self.assertFalse(extracted_bytes_equal(path,'甲\r乙'))
            self.assertFalse(extracted_bytes_equal(path,'甲\n丙'))


if __name__=='__main__':
    unittest.main()
