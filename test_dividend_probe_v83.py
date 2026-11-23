"""Dividend probe missing-evidence and provider fallback invariants."""
from pathlib import Path
import tempfile
import unittest

import pandas as pd

from asr_dividend_probe_v83 import classify_table,collect_cases


class DividendProbeTests(unittest.TestCase):
    def test_a_share_date_required_and_absent_target_is_not_no_event(self):
        with self.assertRaises(ValueError):classify_table(pd.DataFrame({'B股除权除息日':['2026-10-19']}),'ths','2026-10-19')
        result,matched=classify_table(pd.DataFrame({'除权除息日':['2026-10-18',None]}),'eastmoney','2026-10-19')
        self.assertEqual(result['matching_ex_date_rows'],0);self.assertTrue(result['not_found_is_not_no_event']);self.assertTrue(matched.empty)

    def test_duplicate_or_multiple_target_rows_are_preserved(self):
        frame=pd.DataFrame({'除权除息日':['2026-10-19']*2,'方案进度':['实施分配','实施分配']})
        result,matched=classify_table(frame,'eastmoney','2026-10-19')
        self.assertEqual(result['matching_ex_date_rows'],2);self.assertEqual(len(matched),2)

    def test_timeout_switches_to_backup_and_stops_later_primary_calls(self):
        calls=[]
        def attempt(directory,provider,symbol,day):
            calls.append((symbol,provider))
            return dict(provider=provider,symbol=symbol,ok=provider=='ths',error_type='HARD_DEADLINE')
        cases=[dict(symbol=s,target_date='2026-10-19') for s in ['sh600000','sz000001']]
        with tempfile.TemporaryDirectory() as tmp:
            result=collect_cases(cases,Path(tmp),attempt)
        self.assertEqual(calls,[('sh600000','eastmoney'),('sh600000','ths'),('sz000001','ths')])
        self.assertTrue(all(r['selected_provider']=='ths' for r in result))
        self.assertTrue(all(not r['account_settlement_ready'] and not r['primary_issuer_terms_verified'] for r in result))


if __name__ == '__main__':unittest.main()
