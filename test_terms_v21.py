"""Units, correction identity, existing transfer boundaries and coverage safety."""
from copy import deepcopy
import unittest
from decimal import Decimal

import pandas as pd

from asr_terms_v21 import evaluate, overlay
from audit_asr_terms_v21 import source_fields, check_source_event, check_gap_rejection


class ContractSourceTests(unittest.TestCase):
    def setUp(self):
        self.text = ('向全体股东每10股派1.600000元人民币现金，先按每10股派1.520000元，'
            '每10股补缴税款0.240000元，每10股转增15.000000股。股权登记日为：2015年4月29日，'
            '除权除息日为：2015年4月30日。本次所送（转）股于2015年4月30日直接记入股东证券账户。'
            '现金红利将于2015年4月30日；无限售流通股的起始交易日为2015年4月30日。')

    def test_per_ten_units_and_credit_are_independent(self):
        fields = source_fields('sz002665',self.text)
        self.assertEqual(str(fields['cash_per_share']),'0.160000');self.assertEqual(fields['transfer_per_share'],1.5)
        self.assertEqual(fields['announced_short_supplement_per_old_share'],Decimal('.024'))
        self.assertEqual(fields['credit_date'],'2015-04-30')

    def test_missing_payment_or_stock_credit_is_not_inferred(self):
        for token in ['现金红利将于','本次所送（转）股于']:
            with self.subTest(token=token),self.assertRaises(AssertionError): source_fields('sz002665',self.text.replace(token,'未核字段'))

    def test_old_dates_do_not_match_final_review(self):
        fields = source_fields('sz002665',self.text);event = {k:str(v) if k.endswith('_share') else v for k,v in fields.items()}
        event.update(symbol='sz002665',primary_verified=True,primary_sha256='a'*64,announcement_date='2015-04-23',tax_conflict=False)
        item = dict(symbol='sz002665',ex_date='2015-04-30',event=event,source=dict(sha256='a'*64,published_date='2015-04-23'))
        check_source_event(item,self.text)
        with self.assertRaises(AssertionError): check_source_event(item,self.text.replace('4月29日','4月20日').replace('4月30日','4月21日'))

    def test_contract_amount_tampering_rejected(self):
        fields = source_fields('sz002665',self.text);event = {k:str(v) if k.endswith('_share') else v for k,v in fields.items()}
        event.update(symbol='sz002665',primary_verified=True,primary_sha256='a'*64,announcement_date='2015-04-23',tax_conflict=False)
        item = dict(symbol='sz002665',ex_date='2015-04-30',event=event,source=dict(sha256='a'*64,published_date='2015-04-23'))
        for key,value in [('cash_per_share','1.6'),('transfer_per_share','15'),('first_trading_date','2015-04-29')]:
            broken = deepcopy(item);broken['event'][key] = value
            with self.subTest(key=key),self.assertRaises(AssertionError): check_source_event(broken,self.text)

    def test_modern_listing_is_separate_and_credit_remains_unknown(self):
        text = ('每股派发现金红利：人民币0.1元（含税），每股转增股本：1股。股权登记日：2016年6月7日；'
            '除权除息日：2016年6月8日；现金红利发放日：2016年6月8日；新增无限售条件流通股份上市日：'
            '2016年6月13日。公司本次资本公积金转增股本不扣税。')
        fields = source_fields('sh601599',text);self.assertIsNone(fields['credit_date'])
        self.assertNotEqual(fields['first_trading_date'],fields['ex_date'])


class TermReplayTests(unittest.TestCase):
    def setUp(self):
        self.event = dict(event_id='fixture',symbol='sz000758',announcement_date='2013-01-10',record_date='2013-01-15',
            ex_date='2013-01-16',pay_date='2013-01-16',cash_per_share='1',bonus_per_share='0',transfer_per_share='0',
            announced_net_cash_per_share='.95',announced_short_supplement_per_old_share='.15',tax_conflict=False,
            primary_verified=True,primary_sha256='a'*64)
        self.days = pd.bdate_range('2013-01-08','2013-01-18')
        self.orders = [dict(date='2013-01-08',symbol='sz000758',side='buy',quantity=100,original_raw_price='10'),
                       dict(date='2013-01-18',symbol='sz000758',side='sell',quantity=100,original_raw_price='10')]
        self.bars = pd.DataFrame(dict(date=self.days,raw_open=10.,raw_close=10.,source_row_valid=True,is_suspended=False,is_st=False))
        self.catalog = pd.DataFrame([dict(symbol='sz000758',record_date='2013-01-15',ex_date='2013-01-16')])
        self.case = dict(initial_cash_cny=200000,slippage_bps=0)

    def test_cash_dispatch_preserves_order_and_taxes(self):
        c = evaluate(self.case,self.orders,self.bars,self.days,self.catalog,dict(event=self.event,regime='legacy'))
        self.assertEqual(c['status'],'PASS_NATURAL_PERIOD_CASH_SCENARIO_ONLY');self.assertEqual(c['orders'],self.orders)
        self.assertEqual(c['tax_disposals'][0]['supplement_rate'],'0.15')

    def test_supported_integer_transfer_can_exit_odd_lot(self):
        e = dict(self.event,transfer_per_share='1.5',credit_date='2013-01-16',first_trading_date='2013-01-16')
        c = evaluate(self.case,self.orders,self.bars,self.days,self.catalog,dict(event=e,regime='legacy'))
        self.assertEqual(c['status'],'PASS_ANNOUNCED_TRANSFER_CLOSE_SCENARIO_ONLY');self.assertEqual(c['orders'],self.orders)
        self.assertEqual(c['execution_orders'][-1]['quantity'],250);self.assertFalse(c['account_allocation_verified'])

    def test_modern_transfer_is_rejected_without_invented_cash(self):
        e = dict(self.event,transfer_per_share='1',credit_date=None,first_trading_date='2016-06-13',symbol='sh601599',
            announcement_date='2016-06-02',record_date='2016-06-07',ex_date='2016-06-08',pay_date='2016-06-08')
        orders=[dict(o,symbol='sh601599',date='2016-06-01' if o['side']=='buy' else '2016-06-15') for o in self.orders]
        days=pd.bdate_range('2016-06-01','2016-06-15')
        bars=pd.DataFrame(dict(date=days,raw_open=10.,raw_close=10.,source_row_valid=True,is_suspended=False,is_st=False))
        catalog=pd.DataFrame([dict(symbol='sh601599',record_date=e['record_date'],ex_date=e['ex_date'])])
        c = evaluate(self.case,orders,bars,days,catalog,dict(event=e,regime='modern'))
        self.assertEqual(c['status'],'REJECTED');self.assertEqual(c['reason'],'Outside registered old cash/transfer type')
        self.assertNotIn('economic_pnl_cny',c);self.assertEqual(c['events'][0]['credit_date'],None)

    def test_missing_holding_mark_preserves_rejection_and_order(self):
        bars = self.bars[self.bars.date.ne(pd.Timestamp('2013-01-15'))]
        c = evaluate(self.case,self.orders,bars,self.days,self.catalog,dict(event=self.event,regime='legacy'))
        self.assertEqual(c['orders'],self.orders);self.assertEqual(c['rejection_stage'],'raw_bars')
        frame = bars.assign(date=bars.date.dt.strftime('%Y-%m-%d')).set_index('date')
        self.assertEqual(check_gap_rejection(c,frame),['2013-01-15'])

    def test_independent_gap_check_rejects_unrelated_reason_or_fake_pnl(self):
        bars = self.bars[self.bars.date.ne(pd.Timestamp('2013-01-15'))]
        c = evaluate(self.case,self.orders,bars,self.days,self.catalog,dict(event=self.event,regime='legacy'))
        frame = bars.assign(date=bars.date.dt.strftime('%Y-%m-%d')).set_index('date')
        for change in [dict(reason='Insufficient funds'),dict(reason='Missing exact holding mark: 2013-01-16'),dict(economic_pnl_cny='1')]:
            with self.subTest(change=change),self.assertRaises(AssertionError): check_gap_rejection(dict(c,**change),frame)


class TermCoverageTests(unittest.TestCase):
    def setUp(self):
        self.t = dict(account='asr__5bps',symbol='sz000758',batch_id=1,ex_date='2013-01-16')
        self.base = pd.DataFrame([dict(self.t,state='PRIMARY_DATES_ONLY',history_json='[]',current_refs_json='[]',current_reasons_json='[]'),
            dict(self.t,batch_id=2,state='PROVIDER_CANDIDATE_ONLY',history_json='[]',current_refs_json='[]',current_reasons_json='[]')])
        self.c = dict(self.t,case_id='fixture',status='PASS_NATURAL_PERIOD_CASH_SCENARIO_ONLY')

    def test_only_registered_date_row_changes(self):
        out = overlay(self.base,[self.c],[self.t]);self.assertTrue(out.iloc[1].equals(self.base.iloc[1]))
        self.assertEqual(out.iloc[0].state,'LOCAL_SCENARIO_PASS')

    def test_missing_duplicate_unregistered_unknown_and_wrong_state_reject(self):
        for cases in [[],[self.c,self.c],[dict(self.c,batch_id=2)],[dict(self.c,status='PASS_NEW')]]:
            with self.subTest(cases=cases),self.assertRaises(ValueError): overlay(self.base,cases,[self.t])
        b=self.base.copy();b.loc[0,'state']='LOCAL_SCENARIO_PASS'
        with self.assertRaisesRegex(ValueError,'date-only'): overlay(b,[self.c],[self.t])


if __name__ == '__main__': unittest.main()
