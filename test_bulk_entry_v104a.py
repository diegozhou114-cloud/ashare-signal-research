"""Regression: actual immature records omit execution-input and cash fields."""
from copy import deepcopy
import unittest

from asr_bulk_entry_v104a import batch_classify


class SparseImmatureTests(unittest.TestCase):
    def test_sparse_immature_schema_never_reads_execution_inputs(self):
        detail = dict(result=dict(signal_date='2026-10-23', model='asr', slippage_bps=10,
            state='IMMATURE_H5_AT_FROZEN_END', net_return=None, net_pnl_cny=None, sleeve_positive=None))
        original = deepcopy(detail)
        result, proofs = batch_classify(detail, [dict(fact_id='irrelevant', symbol='sz000856', exact_opening_date='2017-04-13')])
        self.assertEqual((result, proofs), (original['result'], []))
        self.assertEqual(detail, original)
        self.assertIsNot(result, detail['result'])


if __name__ == '__main__':
    unittest.main()
