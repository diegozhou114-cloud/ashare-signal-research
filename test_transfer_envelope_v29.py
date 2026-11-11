"""Observable share/cash/tax invariants and genuine rejection boundaries."""
from copy import deepcopy
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

import pandas as pd

from asr_reference_ingest import ROOT
from asr_transfer_envelope_v29 import (PASS, checked_review, load_inputs, modern_transfer_event,
    replay, scenario_branches, verify_original_component)
from asr_validation_v11 import genuine_settlement_gate
from holding_tax_v20 import HoldingCashLedger


class TransferEnvelopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = load_inputs()
        cls.review0 = checked_review()
        cls.spec = json.loads((ROOT/'research/asr_v29_transfer_envelope.json').read_text())

    def setUp(self):
        old, bars, calendar, catalog, interval, status, missing = self.inputs
        self.case = deepcopy(next(c for c in old if c['case_id'] == 'target_3'))
        self.bars, self.calendar, self.catalog = bars.copy(), calendar.copy(), catalog.copy()
        self.interval, self.status, self.missing = deepcopy(interval), deepcopy(status), list(missing)
        self.review = deepcopy(self.review0)
        self.branch = scenario_branches(self.case, self.spec['scenarios']['fee_policy'])[0]

    def result(self):
        return replay(self.case, self.bars, self.calendar, self.catalog, self.review, self.spec,
                      self.branch, self.interval, self.status, self.missing)

    def test_complete_fortyfive_branches_without_outcome_selection(self):
        cases = [c for c in self.inputs[0] if c['case_id'] in self.spec['share_case_ids']]
        self.assertEqual(sum(len(scenario_branches(c, self.spec['scenarios']['fee_policy'])) for c in cases), 45)
        legacy = deepcopy(cases[0]);legacy['economic_pnl_cny'] = '-9999999'
        b = scenario_branches(legacy, self.spec['scenarios']['fee_policy'])
        self.assertEqual(len(b),12)
        self.assertEqual({r['added_quantity'] for r in b}, {399,400})
        self.assertEqual({r['tax_basis'] for r in b}, {'ANNOUNCED_LITERAL','RATE_DERIVED'})

    def test_unverified_capital_source_refuses_all_legacy_branches(self):
        for c in self.inputs[0]:
            if c['symbol'] == 'sz002385':
                for branch in scenario_branches(c, self.spec['scenarios']['fee_policy']):
                    with self.subTest(case=c['case_id'], branch=branch), self.assertRaisesRegex(ValueError,'TAX_SOURCE_UNVERIFIED'):
                        modern_transfer_event(c, self.review)

    def test_source_event_preserved_separate_cash_component(self):
        old = deepcopy(self.case['frozen_event'])
        event, cash = modern_transfer_event(self.case,self.review)
        self.assertEqual(event,old)
        self.assertEqual(self.case['frozen_event'],old)
        self.assertEqual(cash['transfer_per_share'],'0')
        self.assertNotEqual(cash['event_id'],event['event_id'])

    def test_unreviewed_ratio_bonus_cash_dates_and_tax_refused(self):
        for field, value in [('transfer_per_share','2'),('bonus_per_share','1'),('cash_per_share','.2'),
                             ('tax_conflict',True),('credit_date','2016-06-08'),('primary_verified',False),
                             ('first_trading_date','2016-06-08'),('announcement_date','2016-06-09')]:
            c = deepcopy(self.case);c['frozen_event'][field]=value
            with self.subTest(field=field), self.assertRaises(ValueError):
                modern_transfer_event(c,self.review)

    def test_unregistered_branch_refused(self):
        self.branch['fee_multiplier']='3'
        with self.assertRaisesRegex(ValueError,'Unregistered'):
            self.result()

    def test_changed_original_quantity_refused(self):
        self.case['orders'][0]['quantity']+=100
        with self.assertRaisesRegex(ValueError,'original complete'):
            self.result()

    def test_changed_original_row_or_execution_reference_refused(self):
        for field, value in [('source_order_row', 0), ('original_raw_price', '1')]:
            c=deepcopy(self.case);c['orders'][0][field]=value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,'original complete'):
                verify_original_component(c)

    def test_same_day_reentry_component_cannot_be_truncated(self):
        c=deepcopy(next(c for c in self.inputs[0] if c['case_id']=='target_1'))
        self.assertEqual(len(c['orders']),4)
        verify_original_component(c)
        c['orders']=c['orders'][:2];c['batch_ids']=c['batch_ids'][:1]
        with self.assertRaisesRegex(ValueError,'original complete'):
            verify_original_component(c)

    def test_additional_entitlement_requires_new_share_tax_evidence(self):
        self.catalog=pd.concat([self.catalog,pd.DataFrame([dict(symbol='sh601599',record_date='2016-06-15',ex_date='2016-06-16')])],ignore_index=True)
        with self.assertRaisesRegex(ValueError,'Additional unknown'):
            self.result()

    def test_missing_target_entitlement_refused(self):
        self.catalog=self.catalog[~self.catalog.ex_date.eq('2016-06-08')]
        with self.assertRaisesRegex(ValueError,'Missing/additional'):
            self.result()

    def test_missing_or_changed_raw_open_refused(self):
        self.bars=self.bars[self.bars.date.ne('2016-07-07')]
        with self.assertRaisesRegex(ValueError,'Missing original executable'):
            self.result()
        self.setUp();self.bars.loc[self.bars.date.eq('2016-07-07'),'raw_open']=1
        with self.assertRaisesRegex(ValueError,'raw open differs'):
            self.result()

    def test_suspended_or_st_execution_refused(self):
        for field in ['is_suspended','is_st']:
            self.setUp();self.bars.loc[self.bars.date.eq('2016-07-07'),field]=True
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,'executable status'):
                self.result()

    def test_unevidenced_missing_mark_refused(self):
        self.status['2016-04-11']['tradestatus']='1'
        with self.assertRaisesRegex(ValueError,'Unevidenced'):
            self.result()

    def test_future_resumption_price_cannot_change_earlier_reference(self):
        a=self.result()
        self.bars.loc[self.bars.date.eq('2016-07-06'),'raw_close']=999
        # The pre-existing trace also protects against silent trace mutation.
        with self.assertRaisesRegex(ValueError,'reference schedule'):
            self.result()
        from asr_suspension_v22 import reference_schedule
        marks=reference_schedule(self.bars.set_index('date'),self.calendar[(self.calendar>='2016-04-01')&(self.calendar<='2016-07-07')],
             self.case['frozen_event'],self.interval,self.status,self.missing)
        self.assertEqual([s['reference_mark'] for s in a['snapshots'] if s['date']<'2016-07-06'],[m for m in marks if m['date']<'2016-07-06'])

    def test_unknown_tax_age_unused_and_kept_null(self):
        a=self.result()
        self.assertIsNone(a['final_tax_lots'][1]['acquired'])
        self.assertFalse(a['new_share_tax_age_used'])
        self.assertEqual([(r['quantity'],r['tier']) for r in a['tax_disposals']],[(1600,'MEDIUM')])
        self.assertEqual(Decimal(a['final_snapshot']['dividend_tax_reserve']),Decimal('16'))
        self.assertFalse(any(r['kind']=='tax_debit' for r in a['receipts']))

    def test_raw_missing_nav_remains_null_and_claim_not_cash(self):
        a=self.result();s=next(s for s in a['snapshots'] if s['date']=='2016-06-08')
        self.assertIsNone(s['stock_value']);self.assertIsNone(s['share_receivable_value_cny']);self.assertIsNone(s['nav_cny'])
        self.assertEqual(s['share_receivable_quantity'],1600)
        self.assertEqual(Decimal(s['reference_share_receivable_value_cny']),Decimal('18144'))
        self.assertEqual(s['physical_shares']['sh601599'],1600)
        self.assertEqual(Decimal(s['available_cash']),Decimal(s['cash'])-Decimal(s['dividend_tax_reserve']))

    def test_credit_after_close_and_integer_physical_sale(self):
        a=self.result();s=next(s for s in a['snapshots'] if s['date']=='2016-06-13')
        self.assertEqual(s['share_receivable_quantity'],0)
        self.assertEqual(s['physical_shares']['sh601599'],3200)
        self.assertEqual(a['execution_orders'][1]['quantity'],3200)
        self.assertEqual(a['final_snapshot']['physical_shares']['sh601599'],0)
        self.assertEqual(a['final_snapshot']['share_receivable_quantity'],0)

    def test_no_new_share_tax_age_access_during_valid_component(self):
        from holding_tax_v20 import holding_tier
        def tracked(acquired, disposal):
            self.assertIsNotNone(acquired)
            return holding_tier(acquired,disposal)
        with patch('holding_tax_v20.holding_tier',side_effect=tracked):
            self.assertEqual(self.result()['status'],PASS)

    def test_unknown_tax_age_with_actual_new_claim_refuses(self):
        event,cash=modern_transfer_event(self.case,self.review)
        cal=pd.bdate_range('2016-06-01','2016-06-09')
        l=HoldingCashLedger(200000,cal,[cash]);l.on_open(cal[0]);l.buy(event['symbol'],100,10);l.on_close()
        l.tax_lots[0]['acquired']=None
        with self.assertRaises(ValueError):
            for day in cal[1:]:
                l.on_open(day);l.on_close();l.snapshot({event['symbol']:10})

    def test_tplusone_does_not_use_new_tax_date_as_sellable_date(self):
        l=HoldingCashLedger(200000,pd.bdate_range('2016-06-13','2016-06-14'),[])
        l.on_open('2016-06-13');l.buy('sh601599',100,10)
        with self.assertRaisesRegex(ValueError,r'T\+1'):
            l.sell('sh601599',100,10)

    def test_sale_on_assumed_credit_day_cannot_use_close_delivery(self):
        event,cash=modern_transfer_event(self.case,self.review)
        event['first_trading_date']='2016-07-07'
        with patch('asr_transfer_envelope_v29.modern_transfer_event',return_value=(event,cash)):
            with self.assertRaisesRegex(ValueError,'unavailable at original sale'):
                self.result()

    def test_stress_preserves_shares_tax_and_changes_only_fees(self):
        a=self.result();self.branch['fee_multiplier']='4';b=self.result()
        self.assertEqual(a['execution_orders'],b['execution_orders']);self.assertEqual(a['tax_disposals'],b['tax_disposals'])
        extra=sum(Decimal(f['total']) for f in b['fees'])-sum(Decimal(f['total']) for f in a['fees'])
        self.assertEqual(Decimal(a['economic_pnl_cny'])-Decimal(b['economic_pnl_cny']),extra)

    def test_qualification_stays_blocked(self):
        self.assertEqual(genuine_settlement_gate()['status'],'BLOCKED')
        a=self.result();self.assertIsNone(a['qualified_win_rate']);self.assertFalse(a['full_strategy_replay_qualified'])


if __name__=='__main__':
    unittest.main()
