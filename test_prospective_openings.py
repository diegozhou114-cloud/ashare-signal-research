import json
import unittest
from decimal import Decimal

import pandas as pd

from research.audit_public_paper_ledger import audit_scenario
from research.collect_prospective_ex_dates import inspect_page
from research.run_prospective_openings import due_windows


class ProspectiveOpeningTests(unittest.TestCase):
    def test_verified_exit_halt_retains_shares_without_a_close_mark(self):
        signal, entry, exit_day = '2026-11-25', '2026-11-26', '2026-11-27'
        symbol = 'sh600000'
        frame = pd.DataFrame({'raw_open': [10,10], 'amount': [100000,100000]}, index=[signal,entry])
        orders = [dict(symbol=symbol,side='buy',shares=100,fee='5.01',cash_delta='-1006.01')]
        orders.extend(dict(symbol=f'sh600{i:03d}',side='buy',shares=0,reason='ENTRY_INELIGIBLE')
                      for i in range(1,20))
        scenario = dict(slippage_bps=10,orders=orders,net_pnl_cny=None,cash_at_scheduled_exit_cny='198993.99',
                        unresolved=[dict(symbol=symbol,shares=100,reason='SUSPENDED_OR_UNKNOWN')],
                        unresolved_close_mark_cny=None)
        args = (entry,exit_day,signal,entry,lambda _:frame,Decimal(200000),{symbol})
        result = audit_scenario(scenario,*args)
        self.assertEqual(result['pending'],1)
        self.assertFalse(result['settled'])
        with self.assertRaises(AssertionError):
            audit_scenario(dict(scenario,unresolved_close_mark_cny='0.00'),*args)

    def test_opening_window_requires_entry_and_full_holding_period(self):
        settings = dict(fixed_first_signal_date='2026-11-25',primary_hold_sessions=5,
                        secondary_hold_sessions=[1,3],independent_cohort_spacing_benchmark_sessions=5)
        days = ['2026-11-25','2026-11-26','2026-11-27','2026-11-30',
                '2026-12-01','2026-12-02','2026-12-03']
        for cut, expected in [(2,[]),(3,[1]),(4,[]),(5,[3]),(6,[]),(7,[5])]:
            with self.subTest(day=days[cut-1]):
                due = list(due_windows(settings, days[:cut]))
                self.assertEqual([window['horizon_sessions'] for _,window in due], expected)
                for signal, window in due:
                    self.assertEqual(signal,days[0])
                    self.assertEqual(window['entry_date'],days[1])
                    self.assertEqual(window['exit_date'],days[cut-1])

    def test_ex_date_index_requires_complete_pages_and_explicit_empty_response(self):
        encode = lambda obj: json.dumps(obj).encode()
        full = {'success':True,'result':{'count':101,'pages':2,'data':[{}]}}
        self.assertEqual(inspect_page(encode(full),2),(101,2,[{}]))
        self.assertRaises(ValueError,inspect_page,encode(full),1)
        empty = {'success':False,'code':9201,'message':'返回数据为空','result':None}
        self.assertEqual(inspect_page(encode(empty),1),(0,1,[]))
        self.assertRaises(ValueError,inspect_page,encode(dict(empty,code=500)),1)
