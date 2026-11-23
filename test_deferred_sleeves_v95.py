"""Retained-position, payment, missingness and suspension-clock boundaries."""
import unittest

import pandas as pd

from asr_deferred_sleeves_v95 import execute, no_trade_fact, prefix_check
from asr_net_cohorts_v94 import clean, execute as h5_execute


class DeferredSleeveTests(unittest.TestCase):
    def fixture(self, periods=10):
        days=pd.bdate_range('2026-01-05',periods=periods)
        symbols=['sh600637']+[f'sh600{i:03d}' for i in range(1,20)]
        frames={s:pd.DataFrame(dict(raw_open=10.,raw_close=10.,open=10.,close=10.,
            amount=100000000.,is_suspended=False,is_st=False,candidate_interval=True,
            pit_eligible=True,limit_up=11.,limit_down=9.,limit_reference=10.,limit_pct=.1),index=days) for s in symbols}
        scores=pd.DataFrame(dict(date=days[0],symbol=symbols,asr=range(20),ridge=range(20),asr_ranker_v58=range(20)))
        catalog=pd.DataFrame(columns=['symbol','record_date','ex_date'])
        return days,scores,frames,catalog

    def run_case(self, fixture, cash=(), facts=None):
        days,scores,frames,catalog=fixture
        return execute(days,scores,'asr',0,frames,catalog,list(cash),[],[],facts or {})

    def fact(self, start='2026-01-13', bound='2026-01-14'):
        return dict(exit_evidence_origin='PRIMARY',exit_scope='AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY',
            exit_start_date=start,exit_bound_date=bound,exit_start_precision='OPEN',
            exit_start_time_local='',exit_start_session_local='',exit_bound_kind='RESUMPTION_EXCLUSIVE',exit_claim_id='fixture')

    def test_normal_h5_exit_and_checkpoint_equal_frozen_executor(self):
        fixture=self.fixture();days,scores,frames,catalog=fixture
        old=clean(h5_execute(days[:7],scores,'asr',0,frames,catalog,[],[],[])[1])
        result,detail=self.run_case(fixture)
        prefix_check(old,detail,str(days[6].date()))
        self.assertEqual(result['net_pnl_cny'],'-293.60')
        self.assertEqual(result['observed_sessions'],7)
        self.assertEqual(result['extra_sessions_after_scheduled_H5'],0)

    def test_limit_down_retains_900_shares_and_exits_next_open(self):
        fixture=self.fixture();days,scores,frames,catalog=fixture
        frames['sh600637'].at[days[6],'limit_down']=10.
        old=clean(h5_execute(days[:7],scores,'asr',0,frames,catalog,[],[],[])[1])
        result,detail=self.run_case(fixture)
        prefix_check(old,detail,str(days[6].date()))
        self.assertEqual(result['extra_sessions_after_scheduled_H5'],1)
        self.assertEqual(sum(l['quantity'] for l in detail['h5_state']['physical_lots']),900)
        self.assertEqual(detail['h5_state']['cash'],old['result']['end_cash_cny'])
        self.assertEqual(result['end_physical_shares'],0)
        self.assertIsNotNone(result['net_return'])
        self.assertTrue(any(o['date']==str(days[7].date()) and o['side']=='sell' and o['filled_qty']==900 for o in detail['orders']))

    def test_no_sale_before_snapshot_preserves_position_and_null_return(self):
        fixture=self.fixture();days,_,frames,_=fixture
        frames['sh600637'].loc[days[6]:,'limit_down']=10.
        result,_=self.run_case(fixture)
        self.assertEqual(result['end_physical_shares'],900)
        self.assertIsNone(result['net_return'])
        self.assertEqual(result['terminal_reason'],'FROZEN_SNAPSHOT_REACHED_WITH_OPEN_STATE')

    def test_known_pause_explains_missing_bar_without_creating_sale(self):
        fixture=self.fixture();days,_,frames,_=fixture
        frames['sh600637']=frames['sh600637'].drop(days[6])
        row=self.fact();facts={(str(days[0].date()),'sh600637'):[row]}
        result,detail=self.run_case(fixture,facts=facts)
        self.assertEqual(result['extra_sessions_after_scheduled_H5'],2)
        self.assertEqual(len(result['known_suspension_explanations']),2)
        self.assertFalse(any(o['date']<=str(days[7].date()) and o['side']=='sell' and o['symbol']=='sh600637' and o['filled_qty'] for o in detail['orders']))
        self.assertIsNotNone(result['net_return'])
        unexplained,_=self.run_case(fixture)
        self.assertIsNone(unexplained['net_return'])

    def test_afternoon_and_ambiguous_first_day_do_not_cover_open(self):
        for updates in [dict(exit_start_precision='DATE_ONLY'),dict(exit_start_precision=''),
                        dict(exit_start_time_local='13:00'),dict(exit_start_time_local='13:52'),dict(exit_start_time_local='09:30'),
                        dict(exit_start_session_local='AFTERNOON_OPEN'),dict(exit_start_time_local='bad')]:
            row=self.fact();row.update(updates)
            self.assertIsNone(no_trade_fact({('a','s'):[row]},'a','s','2026-01-13'))

    def test_resumption_exclusive_and_unverified_origin_not_covered(self):
        row=self.fact();facts={('a','s'):[row]}
        self.assertIsNotNone(no_trade_fact(facts,'a','s','2026-01-13'))
        self.assertIsNone(no_trade_fact(facts,'a','s','2026-01-14'))
        row['exit_bound_kind']='CONFIRMED_THROUGH_INCLUSIVE'
        self.assertIsNotNone(no_trade_fact(facts,'a','s','2026-01-14'))
        row['exit_evidence_origin']='INHERITED_INVENTORY'
        self.assertIsNone(no_trade_fact(facts,'a','s','2026-01-13'))

    def test_exit_proof_never_exempts_missing_entry(self):
        fixture=self.fixture();days,_,frames,_=fixture
        frames['sh600637']=frames['sh600637'].drop(days[1])
        row=self.fact(str(days[1].date()),str(days[2].date()))
        result,_=self.run_case(fixture,facts={(str(days[0].date()),'sh600637'):[row]})
        self.assertIsNone(result['net_return'])
        self.assertTrue(any(r['reason']=='ENTRY_BAR_MISSING' for r in result['unknown_execution_inputs']))

    def test_partial_capacity_keeps_cash_and_remaining_shares(self):
        fixture=self.fixture();days,_,frames,_=fixture
        frames['sh600637'].at[days[5],'amount']=200000.
        result,detail=self.run_case(fixture)
        sales=[o['filled_qty'] for o in detail['orders'] if o['symbol']=='sh600637' and o['side']=='sell' and o['filled_qty']]
        self.assertEqual(sales,[200,700])
        self.assertEqual(sum(l['quantity'] for l in detail['h5_state']['physical_lots']),700)
        self.assertEqual(result['net_pnl_cny'],'-298.60')

    def test_sold_position_waits_for_later_payment_and_simulated_tax(self):
        fixture=self.fixture();days,_,_,_=fixture
        event=dict(event_id='fixture_cash',symbol='sh600637',announcement_date=str(days[0].date()),
            record_date=str(days[3].date()),ex_date=str(days[4].date()),pay_date=str(days[8].date()),
            cash_per_share='.10',bonus_per_share='0',transfer_per_share='0',primary_verified=True,primary_sha256='a'*64)
        result,detail=self.run_case(fixture,cash=[event])
        self.assertEqual(result['extra_sessions_after_scheduled_H5'],2)
        self.assertEqual(result['end_physical_shares'],0)
        self.assertEqual(result['net_pnl_cny'],'-221.60')
        claim=detail['claims'][0]
        self.assertTrue(claim['paid'])
        self.assertEqual(claim['locked_tax'],claim['tax_paid'])
        self.assertTrue(any(r['date']==str(days[8].date()) and r['kind']=='cash_dividend' for r in detail['simulated_journal']))
        self.assertFalse(any(r.get('actual_broker_debit') for r in detail['simulated_journal']))

    def test_unknown_action_after_h5_remains_interrupted_and_prefix_equal(self):
        fixture=self.fixture();days,scores,frames,catalog=fixture
        frames['sh600637'].loc[days[6]:,'limit_down']=10.
        later=pd.DataFrame([dict(symbol='sh600637',record_date=str(days[7].date()),
            ex_date=str(days[8].date()),record_date_primary_verified=True)])
        old=clean(h5_execute(days[:7],scores,'asr',0,frames,catalog,[],[],[])[1])
        result,detail=self.run_case((days,scores,frames,later))
        prefix_check(old,detail,str(days[6].date()))
        self.assertIsNone(result['net_return'])
        self.assertEqual(result['first_interruption']['reason'],'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')


if __name__=='__main__':
    unittest.main()
