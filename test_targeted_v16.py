"""Boundaries of the one-event full-liquidation transfer scenario."""
from copy import deepcopy
from decimal import Decimal
import unittest

import pandas as pd

from asr_targeted_v16 import transfer_orders, replay_transfer
from audit_asr_targeted_v16 import independent_transfer


class TargetedV16Tests(unittest.TestCase):
    def setUp(self):
        self.days = pd.DatetimeIndex(pd.to_datetime(['2014-04-30','2014-05-05','2014-05-06','2014-05-07','2014-05-08','2014-05-09','2014-05-12']))
        self.event = dict(symbol='sz002502',announcement_date='2014-04-30',record_date='2014-05-08',ex_date='2014-05-09',
            pay_date='2014-05-09',credit_date='2014-05-09',new_share_listing_date='2014-05-09',cash_per_share='.1',
            bonus_per_share='0',transfer_per_share='1',announced_net_cash_per_share='.095',
            announced_short_supplement_per_old_share='.015',tax_conflict=False,primary_verified=True,primary_sha256='a'*64)
        self.orders = [dict(date='2014-04-30',symbol='sz002502',side='buy',quantity=100,original_raw_price='20'),
                       dict(date='2014-05-12',symbol='sz002502',side='sell',quantity=100,original_raw_price='10')]
        self.bars = pd.DataFrame(dict(date=self.days,raw_open=[20]*5+[10]*2,raw_close=[20]*5+[10]*2,
            source_row_valid=True,is_suspended=False,is_st=False))

    def case(self):
        c = dict(case_id='fixture',account='asr__5bps',symbol='sz002502',initial_cash_cny=200000,
            slippage_bps=5,event=self.event,original_orders=self.orders,sessions=self.days.strftime('%Y-%m-%d').tolist())
        c.update(replay_transfer(self.orders,self.bars,self.days,self.event,200000,5));return c

    def test_original_orders_preserved_and_exact_physical_full_exit(self):
        before = deepcopy(self.orders);out = transfer_orders(self.orders,self.event)
        self.assertEqual(self.orders,before);self.assertEqual(out[0]['quantity'],100);self.assertEqual(out[1]['quantity'],200)

    def test_no_extra_dividend_or_tax_on_new_shares(self):
        c = self.case();r = next(r for r in c['receipts'] if r['kind'] == 'cash_dividend')
        self.assertEqual(Decimal(r['gross']),10);self.assertEqual(Decimal(r['cash_delta']),Decimal('9.50'))
        self.assertEqual(Decimal(r['upfront_withholding']),Decimal('.50'))
        self.assertEqual(Decimal(c['final_snapshot']['locked_tax']),Decimal('1.50'))
        self.assertFalse(any(r['kind'] == 'tax_debit' for r in c['receipts']))

    def test_credit_at_close_has_zero_cash_and_no_market_purchase(self):
        c = self.case();credits = [r for r in c['receipts'] if r['kind'] == 'announced_transfer_close']
        self.assertEqual(len(credits),1);self.assertEqual(credits[0]['date'],'2014-05-09')
        self.assertEqual(credits[0]['cash_delta'],'0.00');self.assertTrue(credits[0]['allocation_is_scenario'])
        self.assertEqual(sum(r['kind'] == 'buy' for r in c['receipts']),1)
        held = {s['date']:s['physical_shares']['sz002502'] for s in c['snapshots']}
        self.assertEqual((held['2014-05-08'],held['2014-05-09'],held['2014-05-12']),(100,200,0))

    def test_same_credit_day_exit_and_missing_credit_session_rejected(self):
        orders = deepcopy(self.orders);orders[1]['date'] = '2014-05-09'
        with self.assertRaises(ValueError): transfer_orders(orders,self.event)
        days = self.days[self.days != '2014-05-09']
        with self.assertRaisesRegex(ValueError,'credit session'): replay_transfer(self.orders,self.bars,days,self.event,200000,5)

    def test_fractional_partial_or_extra_orders_rejected(self):
        for patch in [dict(quantity=100.5),dict(quantity=101),dict(quantity=0)]:
            orders = deepcopy(self.orders);orders[0].update(patch)
            with self.subTest(patch=patch),self.assertRaises(ValueError): transfer_orders(orders,self.event)
        orders = deepcopy(self.orders);orders[1]['quantity'] = 50
        with self.assertRaises(ValueError): transfer_orders(orders,self.event)
        with self.assertRaises(ValueError): transfer_orders(self.orders+[self.orders[1]],self.event)

    def test_unverified_basis_or_other_share_action_rejected(self):
        for patch in [dict(transfer_per_share='.5'),dict(bonus_per_share='.1'),dict(announced_net_cash_per_share='.09'),
                      dict(announced_short_supplement_per_old_share='.02'),dict(new_share_listing_date='2014-05-12')]:
            with self.subTest(patch=patch),self.assertRaises(ValueError): transfer_orders(self.orders,dict(self.event,**patch))
        with self.assertRaises(ValueError): replay_transfer(self.orders,self.bars,self.days,dict(self.event,primary_verified=False),200000,5)

    def test_original_acquisition_not_reset_to_transfer_day(self):
        orders = deepcopy(self.orders);orders[0]['date'] = '2014-04-01'
        with self.assertRaises(ValueError): transfer_orders(orders,self.event)

    def test_insufficient_cash_is_not_fixed_by_resizing(self):
        before = deepcopy(self.orders)
        with self.assertRaisesRegex(ValueError,'Insufficient'): replay_transfer(self.orders,self.bars,self.days,self.event,1000,5)
        self.assertEqual(self.orders,before)

    def test_independent_decimal_audit_detects_duplicate_cash_and_share_tampering(self):
        c = self.case();frame = self.bars.assign(date=self.bars.date.dt.strftime('%Y-%m-%d')).set_index('date')
        self.assertEqual(independent_transfer(c,frame)['arithmetic_error_cny'],'0.00')
        for key,value in [('cash','200010'),('dividend_tax_reserve','3'),('physical_shares',{'sz002502':300})]:
            broken = deepcopy(c);broken['snapshots'][-2][key] = value
            with self.subTest(key=key),self.assertRaises(AssertionError): independent_transfer(broken,frame)

    def test_local_pass_does_not_certify_new_share_tax_age_or_real_allocation(self):
        c = self.case()
        self.assertFalse(c['new_share_tax_age_certified']);self.assertFalse(c['new_share_tax_age_used_for_dividend'])
        self.assertFalse(c['account_allocation_verified'])


if __name__ == '__main__': unittest.main()
