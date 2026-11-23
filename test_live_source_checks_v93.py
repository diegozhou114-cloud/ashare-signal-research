"""A successful transport must not qualify stale or inconsistent source data."""
import unittest

import pandas as pd

from research.probe_akshare_live_v93 import check_bars


class SourceChecks(unittest.TestCase):
    def frame(self):
        dates = pd.bdate_range(end='2026-11-17', periods=260).strftime('%Y-%m-%d')
        return pd.DataFrame(dict(date=dates, raw_open=10., raw_close=11., raw_high=12., raw_low=9.,
                                 open=20., close=22., high=24., low=18., adjust_factor=2.,
                                 volume=100., amount=105000.))

    def test_valid_complete_prices(self):
        self.assertTrue(check_bars(self.frame(), '2025-01-01', '2026-11-17')['last_completed_session_present'])

    def test_stale_successful_response_is_not_qualified(self):
        with self.assertRaises(ValueError):
            check_bars(self.frame().iloc[:-1], '2025-01-01', '2026-11-17')

    def test_wrong_volume_unit_is_not_qualified(self):
        bars = self.frame(); bars['volume'] *= 100
        with self.assertRaises(ValueError):
            check_bars(bars, '2025-01-01', '2026-11-17')

    def test_vendor_hfq_must_not_replace_training_formula(self):
        bars = self.frame(); bars.loc[0, 'close'] = 21.
        with self.assertRaises(AssertionError):
            check_bars(bars, '2025-01-01', '2026-11-17')

    def test_future_or_nonfinite_values_are_not_qualified(self):
        for column, value in [('date', '2026-11-18'), ('raw_close', float('nan'))]:
            bars = self.frame(); bars.loc[len(bars)-1, column] = value
            with self.assertRaises(ValueError):
                check_bars(bars, '2025-01-01', '2026-11-17')


if __name__ == '__main__':
    unittest.main()
