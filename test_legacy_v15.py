"""Legacy withholding clocks, cash availability, FIFO and contract boundaries."""
import copy
from decimal import Decimal
import unittest

import pandas as pd

from asr_legacy_v15 import allocation_bounds,replay
from audit_asr_legacy_v15 import independent_cash
from legacy_cash_v15 import LegacyCashLedger,legacy_fees,validate_legacy_event


class LegacyV15Tests(unittest.TestCase):
    def setUp(self):
        self.days = pd.bdate_range('2013-06-17','2013-06-25')
        self.event = dict(event_id='test',symbol='sz000758',announcement_date='2013-06-14',record_date='2013-06-19',
            ex_date='2013-06-20',pay_date='2013-06-24',cash_per_share='1',bonus_per_share='0',transfer_per_share='0',
            announced_net_cash_per_share='.95',announced_short_supplement_per_old_share='.15',
            tax_conflict=False,primary_verified=True,primary_sha256='a'*64)
        self.bars = pd.DataFrame(dict(date=self.days,raw_open=10.,raw_close=10.))

    def ledger(self): return LegacyCashLedger(2000,self.days,[self.event])

    def test_net_receivable_upfront_and_supplement_are_not_double_counted(self):
        ledger = self.ledger()
        for day in self.days:
            ledger.on_open(day)
            if day == self.days[0]: ledger.buy('sz000758',100,10)
            if str(day.date()) == '2013-06-21': ledger.sell('sz000758',100,10)
            ledger.on_close();snap = ledger.snapshot({'sz000758':10})
            if str(day.date()) == '2013-06-20':
                self.assertEqual(Decimal(snap['dividend_receivable']),95)
                self.assertEqual(Decimal(snap['dividend_tax_reserve']),15)
                self.assertEqual(Decimal(snap['nav_cny']),2080)
            if str(day.date()) == '2013-06-21': self.assertEqual(Decimal(snap['locked_tax']),15)
        self.assertEqual(Decimal(snap['cash']),2095);self.assertEqual(Decimal(snap['nav_cny']),2080)
        self.assertFalse(any(r['kind'] == 'tax_debit' for r in ledger.receipts))

    def test_payment_close_does_not_fund_same_open_purchase(self):
        ledger = self.ledger()
        for day in self.days:
            ledger.on_open(day)
            if day == self.days[0]: ledger.buy('sz000758',200,10)
            if str(day.date()) == '2013-06-24':
                self.assertEqual(ledger.cash,0)
                with self.assertRaisesRegex(ValueError,'Insufficient'): ledger.buy('sz000758',100,1)
            ledger.on_close()
            if str(day.date()) == '2013-06-24': self.assertEqual(ledger.cash,190)

    def test_same_day_reentry_keeps_original_legacy_tax_lot(self):
        ledger = self.ledger()
        for day in self.days:
            ledger.on_open(day)
            if day == self.days[0]: ledger.buy('sz000758',100,10)
            if str(day.date()) == '2013-06-21':
                ledger.sell('sz000758',100,10);ledger.buy('sz000758',100,10)
            if day == self.days[-1]: ledger.sell('sz000758',100,10)
            ledger.on_close()
            if str(day.date()) == '2013-06-21':
                self.assertEqual(ledger.claims[0]['locked_tax'],0)
                self.assertEqual(ledger.tax_lots[0]['acquired'],self.days[0])
        self.assertEqual(ledger.claims[0]['locked_tax'],15)

    def test_over_28_days_rejected_without_partial_tax_settlement(self):
        days = pd.bdate_range('2013-06-17','2013-07-19');ledger = LegacyCashLedger(2000,days,[self.event])
        for day in days:
            ledger.on_open(day)
            if day == days[0]: ledger.buy('sz000758',100,10)
            if day == days[-1]:
                ledger.sell('sz000758',100,10);before = copy.deepcopy(ledger.claims)
                with self.assertRaisesRegex(ValueError,'28-day'): ledger.on_close()
                self.assertEqual(before,ledger.claims)
            else: ledger.on_close()

    def test_conflict_share_action_modern_date_and_wrong_net_rejected(self):
        for patch in [dict(tax_conflict=True),dict(bonus_per_share='.1'),dict(ex_date='2015-09-08',pay_date='2015-09-09'),
                      dict(announced_net_cash_per_share='.9'),dict(announced_short_supplement_per_old_share='.2')]:
            with self.subTest(patch=patch),self.assertRaises(ValueError): validate_legacy_event(dict(self.event,**patch))

    def test_old_sz_fee_rate_is_not_modern_and_sh_unresolved(self):
        # 10000 turnover -> commission3, minimum5; transfer0.255 ->0.26; sell stamp10.
        self.assertEqual(legacy_fees('2013-06-17','sz000758',1000,10,'buy'),Decimal('5.26'))
        self.assertEqual(legacy_fees('2013-06-17','sz000758',1000,10,'sell'),Decimal('15.26'))
        for symbol,date in [('sh600005','2013-06-17'),('sz000758','2015-08-01')]:
            with self.assertRaises(ValueError): legacy_fees(date,symbol,1000,10,'buy')

    def test_fractional_bounds_do_not_assert_registry_allocation(self):
        a = allocation_bounds(101,'.45')
        self.assertEqual((a['lower_quantity'],a['upper_quantity']),(45,46));self.assertFalse(a['arithmetic_integer'])
        b = allocation_bounds(100,'.45');self.assertEqual(b['lower_quantity'],45)
        self.assertFalse(b['account_allocation_verified'])
        for q in [0,100.5]:
            with self.assertRaises(ValueError): allocation_bounds(q,'.3')

    def test_independent_cash_reconstruction_detects_wrong_tax(self):
        rows = [dict(date='2013-06-17',symbol='sz000758',side='buy',quantity=100,original_raw_price='10'),
                dict(date='2013-06-21',symbol='sz000758',side='sell',quantity=100,original_raw_price='10')]
        days = self.days[self.days <= '2013-06-24'];bars = self.bars.assign(source_row_valid=True,is_suspended=False,is_st=False)
        case = dict(case_id='test',symbol='sz000758',orders=rows,events=[self.event],initial_cash_cny=2000,slippage_bps=5,
                    sessions=[str(d.date()) for d in days]);case.update(replay(rows,bars,days,[self.event],2000,5))
        frame = bars.assign(date=bars.date.dt.strftime('%Y-%m-%d')).set_index('date')
        audit = independent_cash(case,frame);self.assertEqual(audit['upfront_withholding_cny'],'5.00')
        broken = copy.deepcopy(case);broken['snapshots'][-1]['dividend_tax_reserve'] = '20'
        with self.assertRaises(AssertionError): independent_cash(broken,frame)

    def test_t_plus_one_and_invalid_event_history_rejected(self):
        ledger = self.ledger();ledger.on_open(self.days[0]);ledger.buy('sz000758',100,10)
        with self.assertRaisesRegex(ValueError,r'T\+1'): ledger.sell('sz000758',100,10)
        with self.assertRaisesRegex(ValueError,'Earlier/missing'): LegacyCashLedger(2000,self.days[3:],[self.event])


if __name__ == '__main__': unittest.main()
