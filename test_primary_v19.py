"""Complete-component settlement and coverage boundaries, using synthetic cases."""
from copy import deepcopy
from decimal import Decimal
import json
import unittest

import pandas as pd

from asr_primary_v19 import evaluate, overlay, prepare_event
from audit_asr_primary_v19 import tax_age_violations, verify_tax_rejection


class PrimaryV19Tests(unittest.TestCase):
    def setUp(self):
        self.days = pd.bdate_range('2013-06-17','2013-06-25')
        self.event = dict(event_id='fixture',symbol='sz000758',announcement_date='2013-06-14',
            record_date='2013-06-19',ex_date='2013-06-20',pay_date='2013-06-24',cash_per_share='1',
            bonus_per_share='0',transfer_per_share='0',announced_net_cash_per_share='.95',
            announced_short_supplement_per_old_share='.15',tax_conflict=False,
            primary_verified=True,primary_sha256='a'*64)
        self.orders = [dict(date='2013-06-17',symbol='sz000758',side='buy',quantity=100,original_raw_price='10'),
                       dict(date='2013-06-25',symbol='sz000758',side='sell',quantity=100,original_raw_price='10')]
        self.bars = pd.DataFrame(dict(date=self.days,raw_open=10.,raw_close=10.,
            source_row_valid=True,is_suspended=False,is_st=False))
        self.case = dict(case_id='fixture',symbol='sz000758',initial_cash_cny=200000,slippage_bps=0)

    def replay(self,event=None,regime='legacy',orders=None,bars=None,days=None,capital=200000,catalog=None):
        event = event or self.event
        if catalog is None:
            catalog = pd.DataFrame([{k:event[k] for k in ['symbol','record_date','ex_date']}])
        return evaluate(dict(self.case,initial_cash_cny=capital),orders or self.orders,
            self.bars if bars is None else bars,self.days if days is None else days,catalog,
            dict(event=event,regime=regime))

    def test_legacy_upfront_and_supplement_are_separate(self):
        c = self.replay();self.assertEqual(c['status'],'PASS_LEGACY_CASH_SCENARIO_ONLY')
        receipt = next(r for r in c['receipts'] if r['kind'] == 'cash_dividend')
        self.assertEqual(Decimal(receipt['gross']),100)
        self.assertEqual(Decimal(receipt['upfront_withholding']),5)
        self.assertEqual(Decimal(receipt['cash_delta']),95)
        self.assertEqual(Decimal(c['final_snapshot']['locked_tax']),15)
        self.assertFalse(any(r['kind'] == 'tax_debit' for r in c['receipts']))

    def test_modern_uses_actual_cash_not_ex_reference(self):
        event = dict(self.event,announcement_date='2020-07-06',record_date='2020-07-08',
            ex_date='2020-07-09',pay_date='2020-07-13',cash_per_share='.7',reference_cash_per_share='.662935')
        days = pd.bdate_range('2020-07-07','2020-07-14')
        orders = [dict(self.orders[0],date='2020-07-07'),dict(self.orders[1],date='2020-07-14')]
        bars = self.bars.iloc[:len(days)].copy();bars['date'] = days
        c = self.replay(event,'modern',orders,bars,days)
        self.assertEqual(c['status'],'PASS_FIXED_EXPOSURE_ACCOUNTING_NOT_MODEL_BACKTEST')
        self.assertEqual(Decimal(next(r['cash_delta'] for r in c['receipts'] if r['kind'] == 'cash_dividend')),70)
        self.assertEqual(Decimal(c['final_snapshot']['locked_tax']),14)

    def test_same_day_reentry_keeps_age_and_long_claim_rejected(self):
        days = pd.bdate_range('2013-06-17','2013-07-19')
        orders = [self.orders[0],dict(self.orders[1],date='2013-06-21'),
            dict(self.orders[0],date='2013-06-21'),dict(self.orders[1],date='2013-07-19')]
        bars = pd.DataFrame(dict(date=days,raw_open=10.,raw_close=10.,source_row_valid=True,is_suspended=False,is_st=False))
        self.assertEqual(tax_age_violations(orders,self.event),
            [dict(acquired='2013-06-17',sale_date='2013-07-19',quantity=100,age_days=32)])
        c = self.replay(orders=orders,bars=bars,days=days)
        self.assertEqual(c['rejection_stage'],'ledger_replay');self.assertIn('28-day',c['reason'])
        self.assertEqual(len(c['orders']),4)

    def test_long_component_alone_does_not_imply_long_entitlement(self):
        # The old 100 shares are sold first. A long-lived, post-record lot has no claim.
        orders = [self.orders[0],dict(self.orders[0],date='2013-06-21'),self.orders[1],
                  dict(self.orders[1],date='2013-07-19')]
        self.assertEqual(tax_age_violations(orders,self.event),[])

    def test_28_day_boundary_is_inclusive(self):
        orders = [self.orders[0],dict(self.orders[1],date='2013-07-15')]
        self.assertEqual(tax_age_violations(orders,self.event),[])
        orders[-1]['date'] = '2013-07-16'
        self.assertEqual(tax_age_violations(orders,self.event)[0]['age_days'],29)

    def test_audit_rejection_requires_actual_age_and_exact_cause(self):
        orders = [self.orders[0],dict(self.orders[1],date='2013-07-19')]
        c = dict(orders=orders,event_kind='modern_cash',rejection_stage='ledger_replay',
                 reason='Tax disposal beyond verified short-term scope')
        self.assertEqual(verify_tax_rejection(c,self.event)[0]['age_days'],32)
        for change in [dict(reason='Insufficient cash'),dict(orders=self.orders),dict(rejection_stage='raw_bars')]:
            with self.subTest(change=change),self.assertRaises(AssertionError):
                verify_tax_rejection(dict(c,**change),self.event)

    def test_unsupported_share_types_keep_full_orders(self):
        for changes,reason in [(dict(bonus_per_share='.2',transfer_per_share='.8'),'BONUS_TAX'),
                (dict(transfer_per_share='.9989711'),'FRACTIONAL_ALLOCATION')]:
            c = self.replay(event=dict(self.event,**changes))
            self.assertEqual(c['status'],'REJECTED');self.assertIn(reason,c['reason'])
            self.assertEqual(c['orders'],self.orders)

    def test_multi_batch_transfer_not_truncated_to_target(self):
        orders = [self.orders[0],dict(self.orders[1],date='2013-06-21'),
                  dict(self.orders[0],date='2013-06-21'),self.orders[1]]
        c = self.replay(event=dict(self.event,transfer_per_share='.5'),orders=orders)
        self.assertEqual(c['reason'],'MULTI_BATCH_TRANSFER_UNSUPPORTED');self.assertEqual(len(c['orders']),4)

    def test_single_transfer_keeps_full_150_share_exit(self):
        event = dict(self.event,transfer_per_share='.5',credit_date='2013-06-20',first_trading_date='2013-06-20')
        c = self.replay(event=event)
        self.assertEqual(c['status'],'PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY')
        self.assertEqual(c['orders'][1]['quantity'],100)
        self.assertEqual(c['execution_orders'][1]['quantity'],150)
        self.assertEqual(c['final_snapshot']['physical_shares']['sz000758'],0)

    def test_unresolved_sh_historical_fees_rejected(self):
        event = dict(self.event,symbol='sh600389')
        c = self.replay(event=event)
        self.assertEqual(c['reason'],'SH_COMPLETE_HISTORICAL_INVESTOR_FEES_UNVERIFIED')

    def test_unverified_conflicting_and_wrong_cash_terms_rejected(self):
        for change in [dict(primary_verified=False),dict(tax_conflict=True),dict(primary_sha256='bad'),
                       dict(announced_net_cash_per_share='.9')]:
            c = self.replay(event=dict(self.event,**change))
            self.assertEqual(c['status'],'REJECTED');self.assertEqual(c['rejection_stage'],'primary_terms')
        with self.assertRaisesRegex(ValueError,'Unknown primary tax regime'):
            prepare_event(dict(event=self.event,regime='unknown'),self.orders)

    def test_extra_entitlement_cannot_be_ignored(self):
        catalog = pd.DataFrame([dict(symbol='sz000758',record_date='2013-06-19',ex_date='2013-06-20'),
            dict(symbol='sz000758',record_date='2013-06-21',ex_date='2013-06-24')])
        c = self.replay(catalog=catalog)
        self.assertEqual(c['rejection_stage'],'known_entitlements');self.assertIn('unknown/unsupported',c['reason'])

    def test_invalid_market_status_keeps_rejection(self):
        for field,value in [('is_suspended',True),('is_st',True),('source_row_valid',False)]:
            bars = self.bars.copy();bars.loc[0,field] = value;c = self.replay(bars=bars)
            self.assertEqual(c['status'],'REJECTED');self.assertEqual(c['rejection_stage'],'raw_bars')

    def test_capital_failure_never_resizes_original_orders(self):
        before = deepcopy(self.orders);c = self.replay(capital=100)
        self.assertEqual(c['status'],'REJECTED');self.assertIn('Insufficient',c['reason'])
        self.assertEqual(c['orders'],before);self.assertEqual(self.orders,before)


class PrimaryCoverageTests(unittest.TestCase):
    def setUp(self):
        self.target = dict(account='asr__5bps',batch_id=1,symbol='sz000758',ex_date='2013-06-20')
        self.base = pd.DataFrame([dict(self.target,state='PRIMARY_ACTION_NOT_REPLAYED_V11',history_json='[]',
            current_refs_json='[]',current_reasons_json='[]',evidence_group='preexisting_primary_action'),
            dict(self.target,batch_id=2,state='PROVIDER_CANDIDATE_ONLY',history_json='[]',
                 current_refs_json='[]',current_reasons_json='[]',evidence_group='candidate')])
        self.case = dict(self.target,case_id='fixture',status='PASS_LEGACY_CASH_SCENARIO_ONLY')

    def test_only_registered_pending_target_changes_and_history_appends(self):
        self.base.at[0,'history_json'] = '[{"version":10}]';before = self.base.copy()
        out = overlay(self.base,[self.case])
        self.assertTrue(out.iloc[1].equals(before.iloc[1]));self.assertTrue(self.base.equals(before))
        self.assertEqual(out.at[0,'state'],'LOCAL_SCENARIO_PASS')
        hs = json.loads(out.at[0,'history_json']);self.assertEqual(hs[0],dict(version=10))
        self.assertEqual(hs[-1]['version'],19);self.assertEqual(hs[-1]['mode'],'cohort')
        self.assertEqual(out.at[0,'evidence_group'],'preexisting_primary_action')

    def test_rejection_is_explicit_and_reason_preserved(self):
        c = dict(self.case,status='REJECTED',reason='Long tax age');out = overlay(self.base,[c])
        self.assertEqual(out.at[0,'state'],'EXPLICIT_REJECTION')
        self.assertEqual(json.loads(out.at[0,'current_reasons_json']),['Long tax age'])

    def test_duplicate_missing_and_nonpending_targets_rejected(self):
        for cases in [[self.case,self.case],[dict(self.case,batch_id=9)],[dict(self.case,batch_id=2)]]:
            with self.subTest(cases=cases),self.assertRaises(ValueError): overlay(self.base,cases)

    def test_unknown_pass_and_contract_are_not_settlement(self):
        for status in ['PASS_NEW_KIND','CONTRACT_ONLY_BLOCKED']:
            with self.subTest(status=status),self.assertRaisesRegex(ValueError,'Unknown settlement'):
                overlay(self.base,[dict(self.case,status=status)])


if __name__ == '__main__': unittest.main()
