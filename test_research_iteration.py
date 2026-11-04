"""Economic/causal regression tests; fixtures are synthetic, not market evidence."""
import unittest

import numpy as np
import pandas as pd

from execution_v3 import _prepare
from research_execution import simulate_batches
from run_research_iteration import block_comparison


class ResearchLedgerTests(unittest.TestCase):
    def fixture(self, n=10):
        dates = pd.bdate_range('2024-01-02', periods=n)
        bars = {s:pd.DataFrame(dict(date=dates, open=10., close=10., raw_open=10.,
                                   raw_close=10., adjust_factor=1., amount=1e9,
                                   is_st=False, pit_eligible=True)) for s in ['sh600000','sz000001']}
        pred = pd.DataFrame([(d,s,2-i) for d in dates for i,s in enumerate(bars)], columns=['date','symbol','score'])
        return dates,bars,pred

    def run_case(self, dates, bars, pred, h=3, **kwargs):
        return simulate_batches(pred, _prepare(bars, bars), dates, h,
                                dict(top_k=1, max_position_weight=.5, gross_exposure=.5), **kwargs)

    def test_full_exposure_stress_keeps_cash_nonnegative_after_minimum_fees(self):
        d,b,p=self.fixture()
        # Two 50% slots can approach full exposure but all purchase fees must fit.
        m,e,o,t=simulate_batches(p,_prepare(b,b),d,3,
                                 dict(top_k=2,max_position_weight=.5,gross_exposure=1.),mode='strict')
        self.assertGreater(m['max_exposure_immediately_after_buy'],.98)
        self.assertLessEqual(m['max_exposure_immediately_after_buy'],1.)
        self.assertGreaterEqual(e.cash.min(),0.)
        self.assertEqual(m['passive_over_limit_days'],0)

    def test_fixed_maturity_not_extended_by_reselection(self):
        d,b,p = self.fixture()
        m,e,o,t = self.run_case(d,b,p)
        first = t.iloc[0]
        self.assertEqual(first.entry_date,d[1])
        self.assertEqual(first.exit_date,d[4])
        self.assertEqual(m['config']['rebalance_every'],3)
        self.assertTrue((t[t.closed].exit_date > t[t.closed].entry_date).all())

    def test_exposure_includes_fees_and_blocked_holdings(self):
        d,b,p = self.fixture()
        # First maturity: stock A cannot exit; B leads the new ranking.
        b['sh600000']['limit_reference'] = 10.
        b['sh600000']['limit_up'] = 11.
        b['sh600000']['limit_down'] = 9.
        b['sh600000'].loc[4, ['open','raw_open']] = 9.
        p.loc[(p.date>=d[3])&(p.symbol=='sz000001'),'score'] = 3.
        m,e,o,t = self.run_case(d,b,p)
        self.assertLessEqual(m['max_exposure_immediately_after_buy'],.5+1e-10)
        sells=o[(o.symbol=='sh600000')&(o.side=='sell')]
        self.assertEqual(sells.iloc[0].reason,'limit_down')
        self.assertEqual(sells.iloc[1].date,d[5])
        self.assertEqual(t.iloc[0].exit_date,d[5])

    def test_partial_exit_keeps_original_cost_and_single_batch(self):
        d,b,p = self.fixture()
        b['sh600000'].loc[3,'amount'] = 100000.
        m,e,o,t = self.run_case(d,b,p)
        first=t.iloc[0]
        sales=o[(o.batch_id==0)&(o.side=='sell')]
        self.assertEqual(len(sales),2)
        self.assertEqual(sales.iloc[0].filled_qty,100.)
        self.assertAlmostEqual(first.pnl,first.exit_proceeds-first.entry_cost)

    def test_strict_unknown_fails_closed_but_diagnostic_is_labelled(self):
        d,b,p = self.fixture()
        for s in b:
            b[s]=b[s].drop(columns=['is_st','pit_eligible'])
        m,e,o,t = self.run_case(d,b,p)
        self.assertEqual(m['closed_batches'],0)
        self.assertIsNone(m['win_rate'])
        self.assertTrue((o.reason=='unknown_historical_status').all())
        m,e,o,t = self.run_case(d,b,p,mode='diagnostic')
        self.assertGreater(m['closed_batches'],0)
        self.assertFalse(m['pit_qualified'])
        self.assertTrue((t.historical_status=='unverified_diagnostic').all())
        b['sh600000']['is_st']=True
        m,e,o,t = self.run_case(d,b,p,mode='diagnostic')
        self.assertEqual(len(t),0)  # no silent replacement below top K

    def test_opening_decisions_do_not_see_same_day_close(self):
        d,b,p = self.fixture()
        a=self.run_case(d,b,p)[2]
        b['sh600000'].loc[4,['close','raw_close']]=10.4
        z=self.run_case(d,b,p)[2]
        cols=['date','symbol','side','requested_qty','filled_qty']
        pd.testing.assert_frame_equal(a.loc[a.date==d[4],cols],z.loc[z.date==d[4],cols])

    def test_synthetic_action_preserves_value_and_cash_reconciles(self):
        d,b,p = self.fixture()
        b['sh600000'].loc[3:,['adjust_factor']]=2.
        b['sh600000'].loc[3:,['raw_open','raw_close']]=5.
        m,e,o,t=self.run_case(d,b,p)
        first=o[o.batch_id==0]
        self.assertEqual(first.iloc[1].filled_qty,2*first.iloc[0].filled_qty)
        done=t[t.closed];opened=t[~t.closed]
        self.assertAlmostEqual(e.equity.iloc[-1]-200000.,done.pnl.sum()+opened.marked_pnl.sum(),places=6)
        self.assertGreaterEqual(e.cash.min(),0.)

    def test_terminal_overdue_and_not_yet_due_are_reported(self):
        d,b,p=self.fixture(5)
        b['sh600000']['limit_reference']=10.
        b['sh600000']['limit_up']=11.
        b['sh600000']['limit_down']=10.
        m,e,o,t=self.run_case(d,b,p)
        self.assertEqual(m['overdue_batches'],1)
        self.assertEqual(m['open_batches'],1)
        self.assertIsNone(m['win_rate'])
        self.assertLess(m['open_zero_recovery_pnl'],m['open_marked_pnl'])
        m,e,o,t=self.run_case(d,b,p.iloc[:2],h=5)
        self.assertEqual(m['overdue_batches'],0)

    def test_bootstrap_paired_dates_not_independent_stock_rows(self):
        d,b,p=self.fixture(40)
        m,e,o,t=self.run_case(d,b,p)
        ci=block_comparison(t,t,d,repeats=100)
        self.assertEqual(ci['win_rate_delta_95pct'],[0.,0.])
        self.assertEqual(ci['mean_net_return_delta_95pct'],[0.,0.])


if __name__=='__main__':
    unittest.main()
