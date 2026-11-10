"""Reference prices cannot create executable bars, cash or settlement evidence."""
from copy import deepcopy
from decimal import Decimal as D
import json
import unittest

import pandas as pd

from asr_reference_ingest import ROOT
from asr_suspension_v22 import (PASS, REFERENCE_STATE, check_execution, counts,
    evaluate, overlay, reference_schedule)
from audit_asr_suspension_v22 import independent_ledger, independent_marks


def fixture(transfer=False):
    symbol = 'sz002665' if transfer else 'sz002437'
    event = next(e['event'] for e in json.loads((ROOT/'research/asr_v21_reviewed_terms.json').read_text())['events'] if e['symbol'] == symbol)
    interval = next(e for e in json.loads((ROOT/'research/asr_v22_reviewed_suspension.json').read_text())['intervals'] if e['symbol'] == symbol)
    spec = json.loads((ROOT/'research/asr_v22_suspension_marks.json').read_text())
    target = next(t for t in spec['targets'] if t['symbol'] == symbol)
    calendar = pd.bdate_range(target['entry_date'],target['exit_date']).difference(pd.DatetimeIndex(['2015-05-01']))
    missing = spec['missing_holding_dates'][symbol]
    frame = pd.DataFrame([dict(date=d,raw_open=20.,raw_close=20.,source_row_valid=True,is_suspended=False,is_st=False)
        for d in calendar if str(d.date()) not in missing]).set_index('date')
    status = {str(d.date()):dict(tradestatus='0' if str(d.date()) in missing else '1') for d in calendar}
    orders = [dict(date=target['entry_date'],symbol=symbol,side='buy',quantity=target['original_quantity'],original_raw_price='20'),
        dict(date=target['exit_date'],symbol=symbol,side='sell',quantity=target['original_quantity'],original_raw_price='20')]
    for o in orders:
        o.update(original_notional=str(o['quantity']*20),original_commission='5',original_transfer_fee='0',original_stamp_tax='0')
    case = dict(target,case_id='fixture',initial_cash_cny=200000,slippage_bps=10,
        orders=orders,sessions=calendar.strftime('%Y-%m-%d').tolist())
    catalog = pd.DataFrame([event])
    return case,frame,calendar,catalog,event,interval,status,missing


def replay_fixture(transfer=False):
    c,f,days,catalog,e,i,s,m = fixture(transfer)
    return evaluate(c,f.reset_index(),days,catalog,e,i,s,m)


class SuspensionTests(unittest.TestCase):
    def test_no_mutation_or_observed_nav_imputation(self):
        c,f,days,cat,e,i,s,m = fixture();before = f.copy(deep=True)
        value = evaluate(c,f.reset_index(),days,cat,e,i,s,m)
        self.assertEqual(value['status'],PASS);pd.testing.assert_frame_equal(f,before)
        gaps = [x for x in value['snapshots'] if x['date'] in m]
        self.assertEqual(len(gaps),4)
        self.assertTrue(all(x['stock_value'] is None and x['nav_cny'] is None for x in gaps))
        self.assertTrue(all(x['reference_mark_enables_execution'] is False for x in gaps))
        self.assertIsNotNone(value['final_snapshot']['nav_cny'])

    def test_future_close_cannot_change_prior_reference(self):
        c,f,days,cat,e,i,s,m = fixture(True)
        a = reference_schedule(f,days,e,i,s,m)
        f.loc[pd.Timestamp(i['resume_date']),'raw_close'] = 99999
        b = reference_schedule(f,days,e,i,s,m)
        self.assertEqual([x for x in a if x['date'] < i['resume_date']],
            [x for x in b if x['date'] < i['resume_date']])

    def test_fractional_transfer_ratio_conserves_reference_gross_value(self):
        value = replay_fixture(True);self.assertEqual(value['status'],PASS)
        q = D(value['original_quantity']);mark = next(x for x in value['reference_schedule'] if x['date'] == value['ex_date'])
        self.assertEqual(D(mark['reference_price']),(D(20)-D('.16'))/D('2.5'))
        self.assertEqual(q*D('2.5')*D(mark['reference_price'])+q*D('.16'),q*20)
        self.assertEqual(value['execution_orders'][1]['quantity'],1000)
        self.assertEqual(sum(r['kind'] == 'cash_dividend' for r in value['receipts']),1)
        self.assertEqual(sum(r['kind'] == 'announced_transfer_close' for r in value['receipts']),1)
        self.assertEqual(value['final_snapshot']['physical_shares']['sz002665'],0)

    def test_reference_changes_never_change_cash_or_tax(self):
        c,f,days,cat,e,i,s,m = fixture(True)
        a = evaluate(c,f.reset_index(),days,cat,e,i,s,m)
        f.loc[pd.Timestamp(c['entry_date']),'raw_close'] = 2000
        b = evaluate(c,f.reset_index(),days,cat,e,i,s,m)
        self.assertEqual(a['receipts'],b['receipts'])
        self.assertEqual([(x['cash'],x['available_cash'],x['dividend_tax_reserve']) for x in a['snapshots']],
            [(x['cash'],x['available_cash'],x['dividend_tax_reserve']) for x in b['snapshots']])
        self.assertEqual(a['conditional_economic_pnl_cny'],b['conditional_economic_pnl_cny'])
        self.assertFalse(any(x['kind'] == 'tax_debit' for x in a['receipts']))

    def test_missing_provider_flag_refuses(self):
        c,f,days,cat,e,i,s,m = fixture();del s[m[0]]
        with self.assertRaisesRegex(ValueError,'Unevidenced'): reference_schedule(f,days,e,i,s,m)

    def test_trading_flag_on_missing_date_refuses(self):
        c,f,days,cat,e,i,s,m = fixture();s[m[0]]['tradestatus'] = '1'
        with self.assertRaisesRegex(ValueError,'Unevidenced'): reference_schedule(f,days,e,i,s,m)

    def test_missing_date_outside_official_interval_refuses(self):
        c,f,days,cat,e,i,s,m = fixture();i = dict(i,start_date=m[1])
        with self.assertRaisesRegex(ValueError,'Unevidenced'): reference_schedule(f,days,e,i,s,m)

    def test_arbitrary_gap_is_not_treated_as_suspension(self):
        c,f,days,cat,e,i,s,m = fixture();f = f.drop(pd.Timestamp(c['entry_date']))
        value = evaluate(c,f.reset_index(),days,cat,e,i,s,m)
        self.assertEqual(value['status'],'REJECTED');self.assertEqual(value['rejection_stage'],'raw_execution')
        self.assertNotIn('receipts',value)

    def test_exact_gap_scope_is_required(self):
        c,f,days,cat,e,i,s,m = fixture()
        for changed in [m[:-1],m+[c['exit_date']]]:
            with self.subTest(changed=changed),self.assertRaises(ValueError): reference_schedule(f,days,e,i,s,changed)

    def test_no_suspension_trades_even_with_invented_raw_row(self):
        c,f,days,cat,e,i,s,m = fixture();o = dict(c['orders'][0],date=m[0])
        f.loc[pd.Timestamp(m[0])] = f.iloc[0]
        with self.assertRaisesRegex(ValueError,'Non-trading original order'): check_execution([o],f,s,i,days)

    def test_conflicting_observed_suspension_row_refuses(self):
        c,f,days,cat,e,i,s,m = fixture();f.loc[pd.Timestamp(m[0])] = f.iloc[0];f = f.sort_index()
        with self.assertRaisesRegex(ValueError,'Conflicting'): reference_schedule(f,days,e,i,s,m)

    def test_future_terms_cannot_adjust_price(self):
        c,f,days,cat,e,i,s,m = fixture();e = dict(e,announcement_date=c['exit_date'])
        with self.assertRaisesRegex(ValueError,'Future action'): reference_schedule(f,days,e,i,s,m)

    def test_unknown_modern_transfer_has_price_trace_only(self):
        c,f,days,cat,e,i,s,m = fixture(True);e = dict(e,symbol='sh601599',credit_date=None)
        cat = pd.DataFrame([e]);c = deepcopy(c);c['symbol'] = 'sh601599'
        for o in c['orders']: o['symbol'] = 'sh601599'
        value = evaluate(c,f.reset_index(),days,cat,e,i,s,m)
        self.assertEqual(value['status'],'REJECTED');self.assertEqual(value['rejection_stage'],'action_scope')
        self.assertEqual(sum(x['is_theoretical'] for x in value['reference_schedule']),9)
        self.assertFalse(any(k in value for k in ['snapshots','receipts','execution_orders','conditional_economic_pnl_cny']))


class CoverageTests(unittest.TestCase):
    def fixture(self):
        c = replay_fixture();base = pd.DataFrame([dict(account=c['account'],batch_id=c['batch_id'],symbol=c['symbol'],ex_date=c['ex_date'],
            model='asr',state='EXPLICIT_REJECTION',history_json='[{"version":21}]',current_refs_json='[]',current_reasons_json='[]',date_primary_verified=True)])
        t = {k:c[k] for k in ['account','batch_id','symbol','ex_date']}
        return base,c,t

    def test_separate_reference_state_preserves_prior_history(self):
        b,c,t = self.fixture();out = overlay(b,[c],[t]);v = counts(out)
        self.assertEqual(out.iloc[0].state,REFERENCE_STATE)
        self.assertEqual(json.loads(out.iloc[0].history_json)[0],{'version':21})
        self.assertEqual(v['passed_events'],0);self.assertEqual(v['reference_passed_events'],1)

    def test_duplicate_target_or_case_or_base_refuses(self):
        b,c,t = self.fixture()
        for base,cases,targets in [(b,[c],[t,t]),(b,[c,c],[t]),(pd.concat([b,b],ignore_index=True),[c],[t])]:
            with self.subTest(),self.assertRaises(ValueError): overlay(base,cases,targets)

    def test_missing_or_unregistered_target_refuses(self):
        b,c,t = self.fixture()
        for cases in [[],[dict(c,batch_id=-1)]]:
            with self.subTest(),self.assertRaises(ValueError): overlay(b,cases,[t])

    def test_unknown_outcome_and_wrong_original_state_refuse(self):
        b,c,t = self.fixture()
        with self.assertRaisesRegex(ValueError,'Unknown'): overlay(b,[dict(c,status='PASS')],[t])
        b.loc[0,'state'] = 'LOCAL_SCENARIO_PASS'
        with self.assertRaisesRegex(ValueError,'original gap'): overlay(b,[c],[t])


class IndependentAuditTests(unittest.TestCase):
    def fixture(self):
        c,f,days,cat,e,i,s,m = fixture(True);c = evaluate(c,f.reset_index(),days,cat,e,i,s,m)
        f.index = f.index.strftime('%Y-%m-%d')
        independent_marks(c,f,s,i,e,m);independent_ledger(c,f,c['reference_schedule'])
        return c,f,s,i,e,m

    def test_tampered_reference_or_anchor_rejected(self):
        c,f,s,i,e,m = self.fixture()
        for field,value in [('reference_price','999'),('anchor_date',c['exit_date'])]:
            altered = deepcopy(c);next(x for x in altered['reference_schedule'] if x['is_theoretical'])[field] = value
            with self.subTest(field=field),self.assertRaises(AssertionError): independent_marks(altered,f,s,i,e,m)

    def test_tampered_cash_receipt_rejected(self):
        c,f,s,i,e,m = self.fixture();c['receipts'][0]['cash_delta'] = '0.00'
        with self.assertRaises(AssertionError): independent_ledger(c,f,c['reference_schedule'])

    def test_fabricated_observed_nav_or_spendable_cash_rejected(self):
        c,f,s,i,e,m = self.fixture()
        for field,value in [('nav_cny','200000'),('available_cash','999999'),('reference_mark_enables_execution',True)]:
            altered = deepcopy(c);next(x for x in altered['snapshots'] if x['theoretical_held_mark'])[field] = value
            with self.subTest(field=field),self.assertRaises(AssertionError): independent_ledger(altered,f,altered['reference_schedule'])

    def test_tampered_share_quantity_or_pnl_rejected(self):
        c,f,s,i,e,m = self.fixture();altered = deepcopy(c)
        altered['snapshots'][0]['physical_shares'][c['symbol']] += 1
        with self.assertRaises(AssertionError): independent_ledger(altered,f,altered['reference_schedule'])
        c['conditional_economic_pnl_cny'] = '99999'
        with self.assertRaises(AssertionError): independent_ledger(c,f,c['reference_schedule'])


if __name__ == '__main__': unittest.main()
