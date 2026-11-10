"""Non-unit transfer ratios, whole odd-lot exits and unsupported tax boundaries."""
from copy import deepcopy
from decimal import Decimal
import unittest

import pandas as pd

from asr_share_expansion_v17 import transfer_plan, replay_transfer, validate_scheme
from audit_asr_share_expansion_v17 import independent_transfer


class ShareExpansionV17Tests(unittest.TestCase):
    def setUp(self):
        self.days = pd.DatetimeIndex(pd.to_datetime(['2014-04-30','2014-05-05','2014-05-06','2014-05-07','2014-05-08','2014-05-09','2014-05-12']))
        self.event = dict(symbol='sz002431',announcement_date='2014-04-29',record_date='2014-05-08',ex_date='2014-05-09',
            pay_date='2014-05-09',credit_date='2014-05-09',first_trading_date='2014-05-09',cash_per_share='.05',
            bonus_per_share='0',transfer_per_share='.2',announced_net_cash_per_share='.0475',
            announced_short_supplement_per_old_share='.0075',tax_conflict=False,primary_verified=True,primary_sha256='a'*64)
        self.orders = [dict(date='2014-04-30',symbol='sz002431',side='buy',quantity=400,original_raw_price='20'),
                       dict(date='2014-05-12',symbol='sz002431',side='sell',quantity=400,original_raw_price='10')]
        self.bars = pd.DataFrame(dict(date=self.days,raw_open=[20]*5+[10]*2,raw_close=[20]*5+[10]*2,
            source_row_valid=True,is_suspended=False,is_st=False))

    def case(self,ratio='.2',q=400):
        orders = deepcopy(self.orders)
        for o in orders: o['quantity'] = q
        event = dict(self.event,transfer_per_share=ratio)
        c = dict(case_id='fixture',account='fixture',symbol=event['symbol'],initial_cash_cny=200000,slippage_bps=5,
            event=event,original_orders=orders,sessions=self.days.strftime('%Y-%m-%d').tolist())
        c.update(replay_transfer(orders,self.bars,self.days,event,200000,5));return c

    def test_multiple_ratios_keep_original_orders_and_exact_new_quantity(self):
        before = deepcopy(self.orders)
        for ratio,added,total in [('.2',80,480),('.5',200,600),('1',400,800)]:
            out,n = transfer_plan(self.orders,dict(self.event,transfer_per_share=ratio))
            self.assertEqual((n,out[1]['quantity']),(added,total));self.assertEqual(self.orders,before)

    def test_full_odd_lot_1050_is_sold_without_flooring_or_residual(self):
        c = self.case('.5',700)
        self.assertEqual(c['transferred_quantity'],350);self.assertEqual(c['execution_orders'][1]['quantity'],1050)
        self.assertEqual(c['final_snapshot']['physical_shares']['sz002431'],0)
        self.assertEqual(next(r['quantity'] for r in c['receipts'] if r['kind'] == 'sell'),1050)

    def test_cash_and_tax_only_use_original_entitled_quantity(self):
        for ratio in ['.2','.5','1']:
            c = self.case(ratio);r = next(r for r in c['receipts'] if r['kind'] == 'cash_dividend')
            self.assertEqual(Decimal(r['gross']),20);self.assertEqual(Decimal(r['upfront_withholding']),1)
            self.assertEqual(Decimal(r['cash_delta']),19);self.assertEqual(Decimal(c['final_snapshot']['locked_tax']),3)
            self.assertEqual(sum(x['kind'] == 'buy' for x in c['receipts']),1)
            self.assertFalse(any(x['kind'] == 'tax_debit' for x in c['receipts']))

    def test_fractional_allocation_and_nonpositive_ratios_rejected(self):
        for ratio in ['.333','.0001','0','-1']:
            with self.subTest(ratio=ratio),self.assertRaises(ValueError): transfer_plan(self.orders,dict(self.event,transfer_per_share=ratio))

    def test_bonus_and_transfer_mixture_does_not_use_cash_only_tax(self):
        e = dict(self.event,bonus_per_share='.2',transfer_per_share='.8',cash_per_share='.2',announced_net_cash_per_share='.18')
        with self.assertRaisesRegex(ValueError,'BONUS_TAX'): validate_scheme(e)

    def test_zero_cash_modern_transfer_is_not_assumed_tax_free(self):
        e = dict(self.event,ex_date='2016-09-28',cash_per_share='0',pay_date=None,announced_net_cash_per_share=None)
        with self.assertRaisesRegex(ValueError,'ZERO_CASH'): validate_scheme(e)

    def test_same_day_exit_changed_clocks_and_missing_sessions_rejected(self):
        orders = deepcopy(self.orders);orders[1]['date'] = self.event['credit_date']
        with self.assertRaises(ValueError): transfer_plan(orders,self.event)
        for key in ['credit_date','first_trading_date']:
            with self.assertRaises(ValueError): transfer_plan(self.orders,dict(self.event,**{key:'2014-05-12'}))
        for missing in ['2014-05-08','2014-05-09']:
            days = self.days[self.days != missing]
            with self.assertRaises(ValueError): replay_transfer(self.orders,self.bars,days,self.event,200000,5)

    def test_partial_extra_and_non_round_original_orders_rejected(self):
        orders = deepcopy(self.orders);orders[1]['quantity'] = 100
        with self.assertRaises(ValueError): transfer_plan(orders,self.event)
        with self.assertRaises(ValueError): transfer_plan(self.orders+[self.orders[1]],self.event)
        for q in [0,400.5,401]:
            orders = [dict(o,quantity=q) for o in self.orders]
            with self.assertRaises(ValueError): transfer_plan(orders,self.event)

    def test_announced_tax_basis_and_primary_verification_required(self):
        for patch in [dict(announced_net_cash_per_share='.045'),dict(announced_short_supplement_per_old_share='.01'),
                      dict(primary_verified=False),dict(tax_conflict=True),dict(primary_sha256='bad')]:
            with self.subTest(patch=patch),self.assertRaises(ValueError): replay_transfer(self.orders,self.bars,self.days,dict(self.event,**patch),200000,5)

    def test_transfer_does_not_reset_original_tax_age(self):
        orders = deepcopy(self.orders);orders[0]['date'] = '2014-04-01'
        with self.assertRaises(ValueError): transfer_plan(orders,self.event)

    def test_capital_shortfall_does_not_resize_and_tax_age_stays_uncertified(self):
        before = deepcopy(self.orders)
        with self.assertRaisesRegex(ValueError,'Insufficient'): replay_transfer(self.orders,self.bars,self.days,self.event,1000,5)
        self.assertEqual(before,self.orders);c = self.case()
        self.assertFalse(c['new_share_tax_age_certified']);self.assertFalse(c['new_share_tax_age_used_for_dividend'])
        self.assertFalse(c['account_allocation_verified'])

    def test_independent_audit_detects_cash_tax_share_and_receipt_changes(self):
        c = self.case();frame = self.bars.assign(date=self.bars.date.dt.strftime('%Y-%m-%d')).set_index('date')
        self.assertEqual(independent_transfer(c,frame)['full_exit_quantity'],480)
        for key,value in [('cash','200010'),('dividend_tax_reserve','6'),('physical_shares',{'sz002431':400})]:
            broken = deepcopy(c);broken['snapshots'][-2][key] = value
            with self.subTest(key=key),self.assertRaises(AssertionError): independent_transfer(broken,frame)
        broken = deepcopy(c);broken['receipts'][-1]['date'] = '2014-05-13'
        with self.assertRaises(AssertionError): independent_transfer(broken,frame)


if __name__ == '__main__': unittest.main()
