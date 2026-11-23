"""Ignore set iteration order in diagnostics, never economic value changes."""
from copy import deepcopy
import json
import unittest

from asr_deferred_sleeves_v95a import prefix_check


class PrefixCanonicalTests(unittest.TestCase):
    def fixture(self):
        stale=[dict(symbol='a',last_quote='2026-01-01',calendar_age_days=2),
               dict(symbol='b',last_quote='2026-01-02',calendar_age_days=1)]
        old=dict(candidates=[],orders=[],equity=[dict(date='2026-01-03',cash='100',stale_marks_json=json.dumps(stale))],
            simulated_journal=[],result=dict(end_cash_cny='100',end_physical_shares=0),claims=[],batches=[])
        new=deepcopy(old)
        new['equity'][0]['stale_marks_json']=json.dumps(stale[::-1])
        new['h5_state']=dict(cash='100',claims=[],physical_lots=[],batches=[])
        return old,new

    def test_list_permutation_preserves_all_diagnostic_entries(self):
        old,new=self.fixture()
        prefix_check(old,new,'2026-01-03')

    def test_value_change_and_missing_entry_still_fail(self):
        for mode in ['cash','quote','drop']:
            old,new=self.fixture()
            if mode=='cash':new['equity'][0]['cash']='101'
            else:
                rows=json.loads(new['equity'][0]['stale_marks_json'])
                if mode=='quote':rows[0]['calendar_age_days']=99
                else:rows.pop()
                new['equity'][0]['stale_marks_json']=json.dumps(rows)
            with self.assertRaises(AssertionError):
                prefix_check(old,new,'2026-01-03')


if __name__=='__main__':unittest.main()
