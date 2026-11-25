import json
import unittest

from research.collect_prospective_ex_dates import inspect_page
from research.run_prospective_openings import due_windows


class ProspectiveOpeningTests(unittest.TestCase):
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
