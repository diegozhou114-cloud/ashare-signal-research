"""Economic and missing-data boundaries of the new independent-sleeve study."""
from copy import deepcopy
import unittest

import pandas as pd

from asr_net_cohorts_v94 import ROOT, cash_event, execute, read


class NetCohortTests(unittest.TestCase):
    def fixture(self, start='2026-01-05'):
        dates = pd.bdate_range(start, periods=7)
        symbols = ['sh600637'] + [f'sh600{i:03d}' for i in range(1,20)]
        frames = {s:pd.DataFrame(dict(raw_open=10.,raw_close=10.,open=10.,close=10.,
                    amount=100000000.,is_suspended=False,is_st=False,candidate_interval=True,
                    pit_eligible=True,limit_up=11.,limit_down=9.,limit_reference=10.,limit_pct=.1), index=dates)
                  for s in symbols}
        scores = pd.DataFrame(dict(date=dates[0],symbol=symbols,asr=list(range(20)),
                                   ridge=list(range(20)),asr_ranker_v58=list(range(20))))
        return dates, scores, frames, pd.DataFrame(columns=['symbol','record_date','ex_date'])

    def run_case(self, fixture, events=()):
        dates,scores,frames,catalog = fixture
        return execute(dates,scores,'asr',0,frames,catalog,list(events),[],[])

    def test_flat_prices_lose_assumed_minimum_fees_with_round_lots(self):
        result,detail = self.run_case(self.fixture())
        self.assertEqual(result['net_pnl_cny'],'-293.60')
        self.assertEqual(result['state'],'RESOLVED_RESET_SLEEVE_SIMULATION')
        self.assertEqual(len(detail['batches']),20)
        self.assertTrue(all(b['bought_qty']==900 for b in detail['batches']))
        self.assertTrue(all(b['entry_date']=='2026-01-06' and b['exit_date']=='2026-01-13' for b in detail['batches']))

    def test_missing_entry_does_not_become_known_cash_outcome(self):
        fixture = self.fixture(); dates,_,frames,_ = fixture
        frames['sh600637'] = frames['sh600637'].drop(dates[1])
        result,_ = self.run_case(fixture)
        self.assertIsNone(result['net_return'])
        self.assertIn('EXECUTION_INPUT_UNRESOLVED',result['reasons'])

    def test_limit_down_exit_keeps_unsold_risk(self):
        fixture = self.fixture(); dates,_,frames,_ = fixture
        frames['sh600637'].loc[dates[-1],'limit_down'] = 10.
        result,_ = self.run_case(fixture)
        self.assertEqual(result['end_physical_shares'],900)
        self.assertIsNone(result['net_return'])

    def test_unknown_st_is_unresolved_even_if_executor_blocks_entry(self):
        fixture = self.fixture(); dates,_,frames,_ = fixture
        frames['sh600637']['is_st'] = frames['sh600637'].is_st.astype(object)
        frames['sh600637'].loc[dates[1],'is_st'] = None
        result,_ = self.run_case(fixture)
        self.assertIn('EXECUTION_INPUT_UNRESOLVED',result['reasons'])
        self.assertIsNone(result['net_pnl_cny'])

    def test_literal_cash_event_uses_disclosed_derived_supplement_alias(self):
        review = read(ROOT/'reports_v3/asr_v92/source_review.json')
        mapped = cash_event(review)
        self.assertEqual(mapped['announced_short_supplement_per_old_share'],'0.0060')
        self.assertTrue(mapped['supplement_compatibility_alias_is_derived_not_literal'])
        fixture = self.fixture('2014-07-21')
        result,detail = self.run_case(fixture,[mapped])
        self.assertEqual(result['dividend_gross_cny'],'36.00')
        self.assertEqual(result['dividend_upfront_withholding_cny'],'1.80')
        self.assertEqual(result['tax_supplement_simulated_cny'],'5.40')
        self.assertFalse(any(r.get('actual_broker_debit') for r in detail['simulated_journal']))

    def test_unknown_component_or_changed_quote_is_rejected(self):
        review = read(ROOT/'reports_v3/asr_v92/source_review.json')
        for mode in ['component','quote']:
            bad = deepcopy(review)
            if mode == 'component':
                bad['primary_event']['bonus_per_share'] = None
            else:
                bad['proofs']['terms']['quote'] += '0'
            with self.assertRaises(ValueError):
                cash_event(bad)


if __name__ == '__main__':
    unittest.main()
