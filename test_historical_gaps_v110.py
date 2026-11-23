import unittest

import pandas as pd

from research.probe_historical_gaps_v110 import availability


class HistoricalGapTests(unittest.TestCase):
    def setUp(self):
        self.case = dict(start='2013-04-01', end='2013-04-12', date='2013-04-10', required_session='2013-04-09')
        self.bars = pd.DataFrame([dict(date='2013-04-10', raw_open=10, raw_high=11,
                                      raw_low=9, raw_close=10, volume=1, amount=1000)])

    def test_current_bar_cannot_satisfy_missing_previous_session(self):
        result = availability(self.bars, self.case)
        self.assertFalse(result['source_bar_present'])
        self.assertFalse(result['absence_proves_suspension'])

    def test_zero_volume_quote_does_not_certify_trading_or_settlement(self):
        bars = self.bars.assign(date='2013-04-09', volume=0, amount=0)
        result = availability(bars, self.case)
        self.assertTrue(result['source_bar_present'])
        self.assertFalse(result['positive_volume'])
        self.assertFalse(result['account_settlement_ready'])

    def test_wrong_range_duplicates_or_invalid_values_are_rejected(self):
        for bars in [self.bars.assign(date='2013-04-15'), pd.concat([self.bars]*2),
                     self.bars.assign(date='2013-04-09', raw_open=float('nan'))]:
            with self.assertRaises(ValueError): availability(bars, self.case)


if __name__ == '__main__':
    unittest.main()
