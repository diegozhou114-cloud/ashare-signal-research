"""Preserve table numeric token boundaries in source quotation checks."""
import unittest

from research.verify_local_rights_cells_v72 import literal_in_source


class SourceCellTests(unittest.TestCase):
    def test_zero_cell_remains_distinct_from_next_numeric_cell(self):
        self.assertTrue(literal_in_source('0',['股份总数\n266,700,000\n100.00%\n0\n400,050,000']))

    def test_zero_not_invented_from_larger_or_decimal_number(self):
        for value in ['10','0.1','400,050,000']:
            self.assertFalse(literal_in_source('0',[value]))


if __name__=='__main__':unittest.main()
