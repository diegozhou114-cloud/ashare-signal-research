"""Source clocks, real amount, state and transport preservation; no market forecasts."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import pandas as pd

import asr_forward_baostock_v54 as f


def frame():
    return pd.DataFrame([['2026-11-12','sz.000001','12','12.1','11.9','12','108272119','1273354840.61','1','0'],
                         ['2026-11-13','sz.000001','12','12.2','11.9','12.1','218943001','2624480040.61','1','0']],
                        columns=f.FIELDS.split(','))


class BaostockTests(unittest.TestCase):
    def test_source_shares_to_hands_and_actual_amount_retained(self):
        raw=frame();hfq=raw.copy()
        for c in ['open','high','low','close']:hfq[c]=pd.to_numeric(hfq[c])*100
        b=f.normalize_bs_pair(raw,hfq,'2026-11-13')
        self.assertEqual(b.volume.iloc[0],1082721.19)
        self.assertEqual(b.amount.iloc[0],1273354840.61)
        self.assertEqual(b.close.iloc[-1],1210.)
        self.assertEqual(b.raw_close.iloc[-1],12.1)

    def test_unknown_current_flags_future_and_pair_mismatch_rejected(self):
        raw=frame()
        for invalid in [raw.assign(isST=''),raw.assign(tradestatus='?'),raw.assign(date='2026-11-16'),raw.iloc[:-1]]:
            with self.assertRaises(ValueError):f.normalize_bs_pair(invalid,raw,'2026-11-13')

    def test_source_clock_must_be_current_for_benchmark_and_each_pilot(self):
        valid=[dict(ok=True,last_date='2026-11-13')]*4
        self.assertTrue(f.readiness('2026-11-13','2026-11-13',valid))
        self.assertFalse(f.readiness('2026-11-13','2026-11-12',valid))
        self.assertFalse(f.readiness('2026-11-13','2026-11-13',valid[:3]+[dict(ok=True,last_date='2026-11-12')]))
        self.assertFalse(f.readiness('2026-11-13','2026-11-13',valid[:3]+[dict(ok=False)]))
        self.assertFalse(f.readiness('2026-11-13','2026-11-13',[]))
        self.assertFalse(f.readiness('2026-11-13','2026-11-13',valid[:3]))

    def test_transport_failure_preserves_attempt_before_propagating(self):
        bs=Mock();bs.query_history_k_data_plus.side_effect=TimeoutError('provider timeout')
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'raw.json'
            with self.assertRaises(TimeoutError):f.query(bs,'sz000001','3','2025-01-01','2026-11-13',target)
            text=target.read_text()
            self.assertIn('provider timeout',text)
            self.assertIn('"adjustflag": "3"',text)
            self.assertIn('finished_at',text)


if __name__=='__main__':unittest.main()
