"""Official natural-period examples, FIFO, reserves and unsupported boundaries."""
from copy import deepcopy
from decimal import Decimal
import json
import unittest

import pandas as pd

from holding_tax_v20 import HoldingCashLedger,dividend_cash_amounts,holding_tier,supplement_rate,validate_event,regime_for
from asr_holding_tax_v20 import evaluate,overlay
from audit_asr_holding_tax_v20 import independent_trace


class HoldingTaxTests(unittest.TestCase):
    def setUp(self):
        self.event = dict(event_id='fixture',symbol='sz000758',announcement_date='2013-01-10',
            record_date='2013-01-15',ex_date='2013-01-16',pay_date='2013-01-16',cash_per_share='1',
            bonus_per_share='0',transfer_per_share='0',announced_net_cash_per_share='.95',
            announced_short_supplement_per_old_share='.15',tax_conflict=False,
            primary_verified=True,primary_sha256='a'*64)

    def test_official_january8_month_and_year_examples(self):
        for day,tier in [('2013-02-08','SHORT'),('2013-02-09','MEDIUM'),
                         ('2014-01-08','MEDIUM'),('2014-01-09','LONG')]:
            self.assertEqual(holding_tier('2013-01-08',day),tier)

    def test_official_january28_to31_month_end_examples(self):
        for day in ['28','29','30','31']:
            self.assertEqual(holding_tier('2013-01-'+day,'2013-02-28'),'SHORT')
            self.assertEqual(holding_tier('2013-01-'+day,'2013-03-01'),'MEDIUM')

    def test_natural_month_is_neither28_nor30_days(self):
        self.assertEqual(holding_tier('2020-07-01','2020-08-01'),'SHORT')
        self.assertEqual(holding_tier('2021-02-01','2021-03-02'),'MEDIUM')

    def test_leap_february_month_has29_days(self):
        self.assertEqual(holding_tier('2020-01-31','2020-02-29'),'SHORT')
        self.assertEqual(holding_tier('2020-01-31','2020-03-01'),'MEDIUM')
        self.assertEqual(holding_tier('2020-02-29','2020-03-29'),'SHORT')

    def test_year_has_natural_anniversary_not365_days(self):
        self.assertEqual(holding_tier('2019-03-01','2020-03-01'),'MEDIUM')
        self.assertEqual(holding_tier('2019-03-01','2020-03-02'),'LONG')

    def test_missing_february29_counterpart_is_explicit(self):
        self.assertEqual(holding_tier('2020-02-29','2021-02-28'),'MEDIUM')
        with self.assertRaisesRegex(ValueError,'LEAP_DAY'): holding_tier('2020-02-29','2021-03-01')
        self.assertEqual(holding_tier('2020-02-29','2021-03-02'),'LONG')

    def test_bad_acquisition_disposal_clocks_rejected(self):
        for a,d in [('bad','2020-01-01'),('2020-01-02','2020-01-01')]:
            with self.assertRaises(ValueError): holding_tier(a,d)

    def test_regime_is_record_date_not_payment_or_sale(self):
        self.assertEqual(regime_for('2015-09-07'),'legacy');self.assertEqual(regime_for('2015-09-09'),'modern')
        e = dict(self.event,pay_date='2015-09-10');self.assertEqual(validate_event(e)['pay_date'],'2015-09-10')
        self.assertEqual(supplement_rate(e,'2013-01-08','2015-09-11'),0)
        for day in ['2013-01-01','2015-09-08']:
            with self.assertRaises(ValueError): regime_for(day)

    def test_old_and_modern_supplement_tiers(self):
        modern = dict(self.event,record_date='2020-01-15')
        for event,year,rates in [(self.event,2013,['.15','.05','0']),(modern,2020,['.20','.10','0'])]:
            for day,rate in zip([f'{year}-02-08',f'{year}-02-09',f'{year+1}-01-09'],rates):
                self.assertEqual(supplement_rate(event,f'{year}-01-08',day),Decimal(rate))

    def ledger(self,start='2013-01-08',end='2013-02-11',event=None):
        days = pd.bdate_range(start,end)
        return HoldingCashLedger(10000,days,[event or self.event]),days

    def test_published_cash_coefficients_control_cent_rounding(self):
        event = dict(self.event, literal_cash_coefficients=True,
                     cash_per_share='.1610289', announced_net_cash_per_share='.1529775',
                     announced_short_supplement_per_old_share='.0241542',
                     announced_medium_supplement_per_old_share='.0080514')
        ledger, days = self.ledger(end='2013-01-17', event=event)
        for day in days:
            ledger.on_open(day)
            if day == days[0]:
                ledger.buy(event['symbol'], 1600, 2)
            if day == days[-1]:
                ledger.sell(event['symbol'], 1600, 2)
            ledger.on_close()
        self.assertEqual(ledger.snapshot({})['cash'], '10244.76')
        self.assertEqual(ledger.snapshot({})['locked_tax'], '38.65')
        self.assertEqual(ledger.claims[0]['upfront_tax'], Decimal('12.89'))
        with self.assertRaisesRegex(ValueError, 'coefficients do not reconcile'):
            validate_event(dict(event, announced_short_supplement_per_old_share='.0241539'))

    def test_issuer_rounded_net_cash_is_reconciled_at_published_precision(self):
        event = dict(self.event, literal_cash_coefficients=True, issuer_rounded_net_cash=True,
                     cash_per_share='.28042', announced_net_cash_per_share='.26640',
                     announced_short_supplement_per_old_share='.042063',
                     announced_medium_supplement_per_old_share='.014021')
        self.assertEqual(dividend_cash_amounts(validate_event(event), 10000),
                         (Decimal('2804.20'), Decimal('140.20'), Decimal('2664.00')))
        with self.assertRaisesRegex(ValueError, 'coefficients do not reconcile'):
            validate_event(dict(event, announced_net_cash_per_share='.26641'))
        with self.assertRaisesRegex(ValueError, 'coefficients do not reconcile'):
            validate_event(dict(event, issuer_rounded_net_cash=False))

    def test_old_longer_holding_locks5pct_plus5pct_initial(self):
        ledger,days = self.ledger()
        for day in days:
            ledger.on_open(day)
            if day == days[0]: ledger.buy('sz000758',100,10)
            if day == days[-1]: ledger.sell('sz000758',100,10)
            ledger.on_close()
        snap = ledger.snapshot({})
        self.assertEqual(Decimal(snap['cash']),10095)
        self.assertEqual(Decimal(snap['locked_tax']),5)
        self.assertEqual(Decimal(snap['nav_cny']),10090)
        self.assertEqual(ledger.tax_disposals[-1]['tier'],'MEDIUM')
        self.assertFalse(any(r['kind'] == 'tax_debit' for r in ledger.receipts))

    def test_pending_reserve_releases_after_month_without_cash_refund(self):
        ledger,days = self.ledger();records = {}
        for day in days:
            ledger.on_open(day)
            if day == days[0]: ledger.buy('sz000758',100,10)
            ledger.on_close();records[str(day.date())] = ledger.snapshot({'sz000758':10})
        self.assertEqual(records['2013-02-08']['cash'],records['2013-02-11']['cash'])
        self.assertEqual(Decimal(records['2013-02-08']['dividend_tax_reserve']),15)
        self.assertEqual(Decimal(records['2013-02-11']['dividend_tax_reserve']),5)
        self.assertTrue(records['2013-02-11']['tax_reserve_is_upper_bound'])

    def test_daily_net_reentry_does_not_reset_acquisition(self):
        ledger,days = self.ledger()
        for day in days:
            ledger.on_open(day)
            if day == days[0]: ledger.buy('sz000758',100,10)
            if str(day.date()) == '2013-01-25':
                ledger.sell('sz000758',100,10);ledger.buy('sz000758',100,10)
            if day == days[-1]: ledger.sell('sz000758',100,10)
            ledger.on_close()
        self.assertEqual(len(ledger.tax_disposals),1)
        self.assertEqual(ledger.tax_disposals[0]['acquired'],'2013-01-08')
        self.assertEqual(ledger.tax_disposals[0]['tax_reserve_locked_cny'],'5.00')

    def test_fifo_mixed_lots_keeps_locked_tax_from_each_sale(self):
        ledger,days = self.ledger(end='2013-02-15')
        for day in days:
            ledger.on_open(day);stamp = str(day.date())
            if stamp in ['2013-01-08','2013-01-14']: ledger.buy('sz000758',100,10)
            if stamp == '2013-01-25': ledger.sell('sz000758',100,10)
            if day == days[-1]: ledger.sell('sz000758',100,10)
            ledger.on_close()
        self.assertEqual([d['acquired'] for d in ledger.tax_disposals],['2013-01-08','2013-01-14'])
        self.assertEqual([d['tier'] for d in ledger.tax_disposals],['SHORT','MEDIUM'])
        self.assertEqual(ledger.snapshot({})['locked_tax'],'20.00')

    def test_modern_year_exemption_does_not_fabricate_tax_refund(self):
        e = dict(self.event,announcement_date='2019-01-10',record_date='2019-01-15',ex_date='2019-01-16',pay_date='2019-01-16')
        ledger,days = self.ledger('2019-01-08','2020-01-09',e)
        for day in days:
            ledger.on_open(day)
            if day == days[0]: ledger.buy('sz000758',100,10)
            if day == days[-1]: ledger.sell('sz000758',100,10)
            ledger.on_close()
        self.assertEqual(ledger.snapshot({})['nav_cny'],'10100.00')
        self.assertEqual(ledger.tax_disposals[-1]['supplement_rate'],'0')
        self.assertFalse(any(r['kind'] == 'tax_debit' for r in ledger.receipts))

    def test_payment_close_cannot_fund_same_open_purchase(self):
        ledger = HoldingCashLedger(1000,pd.bdate_range('2013-01-08','2013-01-16'),[self.event])
        for day in ledger.calendar:
            ledger.on_open(day)
            if day == ledger.calendar[0]: ledger.buy('sz000758',100,10)
            if str(day.date()) == '2013-01-16':
                with self.assertRaisesRegex(ValueError,'Insufficient'): ledger.buy('sz000758',100,.9)
            ledger.on_close()
        self.assertEqual(ledger.cash,95)

    def test_unsupported_event_terms_are_not_upgraded(self):
        for change in [dict(bonus_per_share='.1'),dict(transfer_per_share='1'),dict(tax_conflict=True),
                       dict(primary_verified=False),dict(primary_sha256='bad'),dict(announced_net_cash_per_share='.9'),
                       dict(announced_short_supplement_per_old_share=None)]:
            with self.subTest(change=change),self.assertRaises(ValueError): validate_event(dict(self.event,**change))

    def test_tplus1_and_earlier_record_remain_blocked(self):
        ledger,days = self.ledger();ledger.on_open(days[0]);ledger.buy('sz000758',100,10)
        with self.assertRaisesRegex(ValueError,r'T\+1'): ledger.sell('sz000758',100,10)
        with self.assertRaisesRegex(ValueError,'Earlier/missing'):
            HoldingCashLedger(1000,pd.bdate_range('2013-01-16','2013-01-18'),[self.event])

    def test_ambiguous_leap_disposal_rejects_without_partial_tax_commit(self):
        e = dict(self.event,announcement_date='2016-03-01',record_date='2016-03-02',ex_date='2016-03-03',pay_date='2016-03-03')
        ledger,days = self.ledger('2016-02-29','2017-03-01',e)
        for day in days:
            ledger.on_open(day)
            if day == days[0]: ledger.buy('sz000758',100,10)
            if day == days[-1]:
                ledger.sell('sz000758',100,10);before = deepcopy((ledger.tax_lots,ledger.claims,ledger.tax_disposals))
                with self.assertRaisesRegex(ValueError,'LEAP_DAY'): ledger.on_close()
                self.assertEqual((ledger.tax_lots,ledger.claims,ledger.tax_disposals),before)
            else: ledger.on_close()

    def test_ambiguous_unsold_claim_keeps_higher_reserve(self):
        e = dict(self.event,announcement_date='2016-03-01',record_date='2016-03-02',ex_date='2016-03-03',pay_date='2016-03-03')
        ledger,days = self.ledger('2016-02-29','2017-03-02',e);snaps = {}
        for day in days:
            ledger.on_open(day)
            if day == days[0]: ledger.buy('sz000758',100,10)
            ledger.on_close();snaps[str(day.date())] = ledger.snapshot({'sz000758':10})
        self.assertEqual(snaps['2017-03-01']['dividend_tax_reserve'],'10.00')
        self.assertTrue(snaps['2017-03-01']['tax_reserve_is_upper_bound'])
        self.assertEqual(snaps['2017-03-02']['dividend_tax_reserve'],'0.00')

    def test_capital_and_extra_entitlement_do_not_resize(self):
        days = pd.bdate_range('2013-01-08','2013-02-11')
        orders = [dict(date='2013-01-08',symbol='sz000758',side='buy',quantity=100,original_raw_price='10'),
                  dict(date='2013-02-11',symbol='sz000758',side='sell',quantity=100,original_raw_price='10')]
        bars = pd.DataFrame(dict(date=days,raw_open=10.,raw_close=10.,source_row_valid=True,is_suspended=False,is_st=False))
        catalog = pd.DataFrame([dict(symbol='sz000758',record_date='2013-01-15',ex_date='2013-01-16')])
        case = dict(initial_cash_cny=100,slippage_bps=0)
        result = evaluate(case,orders,bars,days,catalog,self.event)
        self.assertIn('Insufficient',result['reason']);self.assertEqual(result['orders'],orders)
        extra = pd.concat([catalog,pd.DataFrame([dict(symbol='sz000758',record_date='2013-01-17',ex_date='2013-01-18')])])
        result = evaluate(dict(case,initial_cash_cny=10000),orders,bars,days,extra,self.event)
        self.assertEqual(result['rejection_stage'],'known_entitlements')

    def test_independent_reconstruction_detects_amount_share_and_tier_tampering(self):
        days = pd.bdate_range('2013-01-08','2013-02-11')
        bars = pd.DataFrame(dict(date=days,raw_open=10.,raw_close=10.,source_row_valid=True,is_suspended=False,is_st=False))
        orders = [dict(date='2013-01-08',symbol='sz000758',side='buy',quantity=100,original_raw_price='10'),
                  dict(date='2013-02-11',symbol='sz000758',side='sell',quantity=100,original_raw_price='10')]
        catalog = pd.DataFrame([dict(symbol='sz000758',record_date='2013-01-15',ex_date='2013-01-16')])
        c = evaluate(dict(case_id='fixture',account='asr__fixture',symbol='sz000758',initial_cash_cny=200000,slippage_bps=0),
            orders,bars,days,catalog,self.event)
        frame = bars.assign(date=bars.date.dt.strftime('%Y-%m-%d')).set_index('date')
        self.assertEqual(independent_trace(c,frame)['supplement_reserve_cny'],'5.00')
        for kind in ['cash','shares','tier','receipt']:
            broken = deepcopy(c)
            if kind == 'cash': broken['snapshots'][-1]['nav_cny'] = '200000'
            elif kind == 'shares': broken['snapshots'][-1]['physical_shares']['sz000758'] = 100
            elif kind == 'tier': broken['tax_disposals'][0]['tier'] = 'SHORT'
            else: broken['receipts'][-1]['cash_delta'] = '0'
            with self.subTest(kind=kind),self.assertRaises(AssertionError): independent_trace(broken,frame)


class PeriodCoverageTests(unittest.TestCase):
    def setUp(self):
        self.target = dict(account='asr__5bps',symbol='sz000758',batch_id=1,ex_date='2013-01-16')
        self.base = pd.DataFrame([dict(self.target,state='EXPLICIT_REJECTION',history_json='[{"version":19}]',
            current_refs_json='[]',current_reasons_json='["28-day scope"]'),
            dict(self.target,batch_id=2,state='PROVIDER_CANDIDATE_ONLY',history_json='[]',current_refs_json='[]',current_reasons_json='[]')])
        self.case = dict(self.target,case_id='fixture',status='PASS_NATURAL_PERIOD_CASH_SCENARIO_ONLY')

    def test_new_result_preserves_prior_rejection_and_other_rows(self):
        out = overlay(self.base,[self.case],[self.target])
        self.assertTrue(out.iloc[1].equals(self.base.iloc[1]));self.assertEqual(out.at[0,'state'],'LOCAL_SCENARIO_PASS')
        hs = json.loads(out.at[0,'history_json']);self.assertEqual(hs[0],{'version':19});self.assertEqual(hs[-1]['version'],20)

    def test_all_registered_rows_required(self):
        with self.assertRaisesRegex(ValueError,'Incomplete'): overlay(self.base,[],[self.target])

    def test_duplicate_unknown_and_outside_cases_rejected(self):
        for cases in [[self.case,self.case],[dict(self.case,batch_id=2)],[dict(self.case,status='PASS_NEW')]]:
            with self.subTest(cases=cases),self.assertRaises(ValueError): overlay(self.base,cases,[self.target])


if __name__ == '__main__': unittest.main()
