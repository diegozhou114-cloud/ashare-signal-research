"""Synthetic conservation and refusal cases, run before any v48 market PnL."""
from copy import deepcopy
from decimal import Decimal as D, ROUND_HALF_UP
import unittest

import pandas as pd

from fractional_settlement_v48 import ASSUMPTION, TARGET, FractionalScenarioLedger, ScenarioReplay
from physical_replay_v45 import PhysicalReplay, buy_quantity, order_fees
from test_transfer_settlement_v44 import transfer
from test_physical_replay_v35 import fixture

SYMBOL = 'sz002385'


def event(**extra):
    return transfer(event_id=TARGET,symbol=SYMBOL,announcement_date='2013-05-22',
        record_date='2013-05-27',ex_date='2013-05-28',pay_date='2013-05-28',
        credit_date='2013-05-28',first_trading_date='2013-05-28',
        cash_per_share='0.1798148',bonus_per_share='0',transfer_per_share='0.9989711',
        announced_net_cash_per_share='0.1708241',announced_short_supplement_per_old_share='0.0269721',
        announced_medium_supplement_per_old_share='0.0089907') | extra


def case(q=500,allocated=499,**extra):
    e = event()
    return dict(event_id=TARGET,original_qty=q,transfer_qty=allocated,primary_sha256=e['primary_sha256'],
        source_review_sha256=e['source_review_sha256'],protocol_sha256='d'*64,
        assumption_kind=ASSUMPTION,actual_allocation_verified=False) | extra


def cents(v):
    return v.quantize(D('.01'),rounding=ROUND_HALF_UP)


def prepare(allocated=499,q=500,extra=(),selected=True):
    dates = pd.bdate_range('2013-05-20',periods=30)
    l = FractionalScenarioLedger(20000,dates,[],[event(),*extra],case(q,allocated) if selected else None)
    for i,day in enumerate(dates[:6]):
        l.on_open(day)
        if i == 2:
            l.buy(SYMBOL,q,10)
        reason = l.scope_guard(day,'RECORD_CLOSE')
        if reason:
            return l,reason
        l.on_close()
    return l,None


class FractionalCases(unittest.TestCase):
    def test_pure_premium_credit_changes_shares_without_booked_cash(self):
        ledger, refusal = prepare()
        self.assertIsNone(refusal)
        ledger.events.append(dict(event_id='pure_premium', symbol='sz002664', tax_regime='legacy',
            record_date='2013-05-30', ex_date='2013-05-31', pay_date='2013-05-31',
            credit_date='2013-05-31', first_trading_date='2013-05-31',
            cash_per_share='0', bonus_per_share='0', transfer_per_share='.5',
            announced_net_cash_per_share='0', announced_short_supplement_per_old_share='0',
            announced_medium_supplement_per_old_share='0', literal_mixed_coefficients=True,
            verified_legacy_whole_transfer=True, pure_premium_transfer=True))
        for day in pd.bdate_range('2013-05-28', '2013-05-30'):
            ledger.on_open(day)
            if day == pd.Timestamp('2013-05-29'):
                ledger.buy('sz002664', 200, 10)
            self.assertIsNone(ledger.scope_guard(day, 'RECORD_CLOSE'))
            ledger.on_close()
        cash = ledger.cash
        ledger.on_open('2013-05-31')
        self.assertEqual(ledger.quantities(ledger.physical_lots)['sz002664'], 300)
        self.assertEqual(ledger.new_credits[0]['transfer_qty'], 100)
        ledger.on_close()
        self.assertEqual(ledger.cash, cash)
        kinds = {row['kind'] for row in ledger.receipts if row.get('event_id') == 'pure_premium'}
        self.assertEqual(kinds, {'MIXED_SHARE_CREDIT'})

    def test_verified_premium_checks_each_original_tax_lot_before_credit(self):
        dates = pd.bdate_range('2013-05-20', '2014-06-23')
        for allocation_case in (None, case()):
            for ratio in ('0.8', '0.805'):
                with self.subTest(fractional_scenario=allocation_case is not None, ratio=ratio):
                    e = transfer(event_id='verified_premium', symbol=SYMBOL,
                        announcement_date='2014-06-13', record_date='2014-06-19',
                        ex_date='2014-06-20', pay_date='2014-06-20',
                        credit_date='2014-06-20', first_trading_date='2014-06-20',
                        cash_per_share='0.20', transfer_per_share=ratio,
                        announced_net_cash_per_share='0.19', announced_short_supplement_per_old_share='0.03',
                        announced_medium_supplement_per_old_share='0.01', verified_legacy_whole_transfer=True)
                    ledger = FractionalScenarioLedger(20000, dates, [], [event(), e], allocation_case)
                    for day in dates[dates < '2014-06-20']:
                        ledger.on_open(day)
                        if day == pd.Timestamp('2014-04-01'):
                            ledger.buy(SYMBOL, 500, 10)
                        elif day == pd.Timestamp('2014-06-03'):
                            ledger.buy(SYMBOL, 100, 10)
                        refusal = ledger.scope_guard(day, 'RECORD_CLOSE')
                        if refusal:
                            break
                        ledger.on_close()
                    if ratio == '0.805':
                        self.assertEqual(D(ratio) * 600, 483)
                        self.assertEqual(refusal['reason'], 'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')
                        self.assertFalse(ledger.claims)
                        continue
                    self.assertIsNone(refusal)
                    ledger.on_open('2014-06-20')
                    self.assertEqual([c['transfer_qty'] for c in ledger.new_credits], [400, 80])
                    self.assertEqual(ledger.quantities(ledger.physical_lots)[SYMBOL], 1080)
                    ledger.sell(SYMBOL, 1080, 9)
                    ledger.on_close()
                    self.assertEqual([row['tier'] for row in ledger.tax_disposals], ['MEDIUM', 'SHORT'])
                    self.assertEqual([claim['locked_tax'] for claim in ledger.claims], [D('5'), D('3')])
                    self.assertEqual(sum(claim['net_cash'] for claim in ledger.claims), D('114'))

    def test_verified_premium_can_settle_a_medium_term_original_lot_with_integral_credit(self):
        dates = pd.bdate_range('2014-04-01', '2014-06-24')
        for ratio in ('0.8', '0.801'):
            with self.subTest(ratio=ratio):
                e = transfer(event_id='verified_premium', symbol=SYMBOL,
                    announcement_date='2014-06-13', record_date='2014-06-19',
                    ex_date='2014-06-20', pay_date='2014-06-20',
                    credit_date='2014-06-20', first_trading_date='2014-06-20',
                    cash_per_share='0.20', transfer_per_share=ratio,
                    announced_net_cash_per_share='0.19', announced_short_supplement_per_old_share='0.03',
                    announced_medium_supplement_per_old_share='0.01', verified_legacy_whole_transfer=True)
                ledger = FractionalScenarioLedger(20000, dates, [], [e])
                for day in dates[dates < '2014-06-20']:
                    ledger.on_open(day)
                    if day == dates[0]:
                        ledger.buy(SYMBOL, 100, 10)
                    refusal = ledger.scope_guard(day, 'RECORD_CLOSE')
                    if refusal:
                        break
                    ledger.on_close()
                if ratio == '0.801':
                    self.assertEqual(refusal['reason'], 'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')
                    continue
                self.assertIsNone(refusal)
                ledger.on_open('2014-06-20')
                self.assertEqual(ledger.quantities(ledger.physical_lots)[SYMBOL], 180)
                ledger.sell(SYMBOL, 180, 9)
                ledger.on_close()
                self.assertEqual(ledger.tax_disposals[-1]['tier'], 'MEDIUM')
                self.assertEqual(ledger.claims[0]['locked_tax'], D('1.00'))
                self.assertEqual(ledger.claims[0]['net_cash'], D('19.00'))

    def test_both_alternatives_preserve_source_cash_and_original_tax_basis(self):
        for allocated in [499,500]:
            with self.subTest(allocated=allocated):
                l,reason = prepare(allocated)
                self.assertIsNone(reason)
                l.on_open('2013-05-28')
                self.assertEqual(l.events[0]['transfer_per_share'],'0.9989711')
                self.assertEqual(l.new_credits[0]['transfer_qty'],allocated)
                self.assertEqual(l.new_credits[0]['theoretical_transfer_qty'],'499.4855500')
                self.assertFalse(l.new_credits[0]['actual_allocation_verified'])
                self.assertEqual(l.quantities(l.physical_lots)[SYMBOL],500+allocated)
                self.assertIsNone(l.tax_lots[-1]['acquired'])
                self.assertTrue(l.tax_lots[-1]['tax_age_unknown'])
                l.sell(SYMBOL,500+allocated,5,5)
                l.on_close();l.simulate_tax_debit()
                expected_net = cents(D('0.1708241')*500)
                expected_tax = cents(D('0.0269721')*500)
                self.assertEqual(l.cash,D(20000)-5000+(500+allocated)*5-5+expected_net-expected_tax)
                self.assertEqual(l.claims[0]['original_qty'],500)
                self.assertEqual(l.claims[0]['net_cash'],expected_net)
                self.assertEqual(l.claims[0]['tax_paid'],expected_tax)
                self.assertEqual(l.tax_disposals[0]['quantity'],500)
                self.assertEqual(l.quantities(l.tax_lots).get(SYMBOL,0),0)
                self.assertEqual(l.tax_reserve(),0)

    def test_four_hundred_share_cases_keep_distinct_integer_credits(self):
        for allocated in [399,400]:
            l,reason = prepare(allocated,400)
            self.assertIsNone(reason)
            l.on_open('2013-05-28')
            self.assertEqual(l.new_credits[0]['transfer_qty'],allocated)
            self.assertEqual(l.quantities(l.physical_lots)[SYMBOL],400+allocated)

    def test_no_case_preserves_deterministic_fractional_refusal(self):
        _,reason = prepare(selected=False)
        self.assertEqual(reason['reason'],'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')

    def test_invalid_allocation_or_provenance_rejects_at_construction(self):
        for edit in [dict(transfer_qty=498),dict(transfer_qty=501),dict(transfer_qty=499.0),
                     dict(original_qty=True),dict(original_qty=0),dict(event_id='other'),
                     dict(primary_sha256='b'*64),dict(source_review_sha256='a'*64),
                     dict(protocol_sha256='bad'),dict(assumption_kind='actual'),dict(actual_allocation_verified=True)]:
            with self.subTest(edit=edit),self.assertRaises(ValueError):
                FractionalScenarioLedger(20000,pd.bdate_range('2013-05-20',periods=10),[],[event()],case(**edit))

    def test_actual_ratio_and_zero_bonus_chain_cannot_be_replaced(self):
        for edit in [dict(transfer_per_share='1'),dict(zero_bonus_certification=None),
                     dict(primary_verified=False),dict(bonus_per_share='.1'),dict(symbol='sz000001')]:
            with self.subTest(edit=edit),self.assertRaises(ValueError):
                FractionalScenarioLedger(20000,pd.bdate_range('2013-05-20',periods=10),[],[event(**edit)],case())

    def test_quantity_mismatch_and_failed_credit_do_not_mutate_accounts(self):
        l,_ = prepare()
        l.claims[0]['original_qty'] = 400
        before = deepcopy((l.cash,l.day,l.closed,l.physical_lots,l.tax_lots,l.receipts))
        with self.assertRaisesRegex(ValueError,'ORIGINAL_QUANTITY_MISMATCH'):
            l.on_open('2013-05-28')
        self.assertEqual((l.cash,l.day,l.closed,l.physical_lots,l.tax_lots,l.receipts),before)
        l,_ = prepare()
        l.physical_lots[0]['quantity'] = 400
        self.assertEqual(l.scope_guard('2013-05-27','RECORD_CLOSE')['reason'],'SCENARIO_ORIGINAL_QUANTITY_MISMATCH')

    def test_ordinary_t1_and_hundred_share_buys_remain_enforced(self):
        dates = pd.bdate_range('2013-05-20',periods=10)
        l = FractionalScenarioLedger(20000,dates,[],[event()],case())
        l.on_open(dates[0]);l.buy(SYMBOL,500,10)
        with self.assertRaisesRegex(ValueError,'T\\+1'):
            l.sell(SYMBOL,500,10)
        with self.assertRaisesRegex(ValueError,'round lots'):
            l.buy('sz000001',99,10)

    def test_odd_total_sale_allowed_partial_and_same_day_rebuy_refused(self):
        l,_ = prepare();l.on_open('2013-05-28')
        before = deepcopy((l.cash,l.physical_lots,l.tax_lots))
        with self.assertRaisesRegex(ValueError,'PARTIAL'):
            l.sell(SYMBOL,900,5)
        self.assertEqual((l.cash,l.physical_lots,l.tax_lots),before)
        l.sell(SYMBOL,999,5)
        with self.assertRaisesRegex(ValueError,'SAME_DAY_REBUY'):
            l.buy(SYMBOL,100,5)

    def test_minimum_commission_and_reinvestment_budget_use_actual_proceeds(self):
        budgets = []
        for allocated in [499,500]:
            l,_ = prepare(allocated);l.on_open('2013-05-28')
            fees = order_fees('2013-05-28','sell',D(500+allocated)*5)
            self.assertEqual(fees['commission'],D(5))
            l.sell(SYMBOL,500+allocated,5,fees['total']);l.on_close();l.simulate_tax_debit()
            l.on_open('2013-05-29')
            budget = l.available_cash();budgets.append(budget)
            q = buy_quantity('2013-05-29',7,budget)
            fee = order_fees('2013-05-29','buy',D(q)*7)['total']
            self.assertEqual(q%100,0)
            self.assertLessEqual(D(q)*7+fee,budget)
            l.buy('sz000001',q,7,fee)
            self.assertGreaterEqual(l.cash,0)
        self.assertEqual(budgets[1]-budgets[0],D(5))

    def test_unknown_new_share_tax_age_and_other_fractional_events_still_stop(self):
        l,_ = prepare();l.on_open('2013-05-28');l.on_close()
        another = event(event_id='later',record_date='2013-05-29',ex_date='2013-05-30',
                        pay_date='2013-05-30',credit_date='2013-05-30',first_trading_date='2013-05-30')
        l.events.append(another)
        self.assertEqual(l.scope_guard('2013-05-29','RECORD_CLOSE')['reason'],'NEW_SHARE_TAX_AGE_REQUIRED_FOR_ANOTHER_RECORD')
        l,_ = prepare()
        other = event(event_id='other',symbol='sz000001',transfer_per_share='.5001')
        l.events.insert(0,other)
        l.physical_lots.append(dict(symbol='sz000001',quantity=100,acquired=pd.Timestamp('2013-05-24')))
        self.assertEqual(l.scope_guard('2013-05-27','RECORD_CLOSE')['reason'],'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')

    def test_short_tax_domain_and_single_lot_guards_stay_active(self):
        l,_ = prepare();l.on_open('2013-05-28');l.on_close()
        self.assertEqual(l.scope_guard('2013-06-25','PRE_OPEN')['reason'],'MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN')
        l,_ = prepare()
        l.physical_lots.append(dict(symbol=SYMBOL,quantity=100,acquired=pd.Timestamp('2013-05-24')))
        self.assertEqual(l.scope_guard('2013-05-27','RECORD_CLOSE')['reason'],'MIXED_SINGLE_LOT_SCOPE_EXCEEDED')

    def test_listing_date_and_missing_source_terms_are_not_bypassed(self):
        l,_ = prepare();l.on_open('2013-05-28')
        l.physical_lots[-1]['first_trading_date'] = '2013-05-29'
        with self.assertRaisesRegex(ValueError,'listing clock'):
            l.sell(SYMBOL,999,5)
        with self.assertRaises(ValueError):
            FractionalScenarioLedger(20000,pd.bdate_range('2013-05-20',periods=10),[],[event(credit_date=None)],case())

    def test_replay_inherits_frozen_execution_and_preserves_no_case_outputs(self):
        _,bars,scores,_ = fixture(18)
        bars.index = pd.bdate_range('2013-05-20',periods=18)
        bars[['raw_open','raw_close','open','close']] = 20.0
        bars.loc['2013-05-28':,['raw_open','raw_close']] = 10.0
        scores = scores.iloc[:1].copy();scores['date'] = bars.index[0];scores['symbol'] = SYMBOL
        catalog = pd.DataFrame([dict(symbol=SYMBOL,record_date='2013-05-27',ex_date='2013-05-28')])
        args = (bars.index,scores,'asr',5,{SYMBOL:bars},catalog,[])
        before = PhysicalReplay(*args,mixed_events=[event()]).run()
        after = ScenarioReplay(*args,mixed_events=[event()]).run()
        self.assertEqual(before[0],after[0])
        for a,b in zip(before[1:],after[1:]):pd.testing.assert_frame_equal(a,b)
        self.assertIs(ScenarioReplay.run,PhysicalReplay.run)
        for allocated in [399,400]:
            r = ScenarioReplay(*args,mixed_events=[event()],allocation_case=case(400,allocated))
            summary,_,orders,batches,_ = r.run()
            self.assertIsNone(summary['first_interruption'])
            sells = orders[orders.side.eq('sell') & orders.filled_qty.gt(0)]
            self.assertEqual(sells.iloc[0].filled_qty,400+allocated)
            self.assertEqual(r.ledger.claims[0]['economic_batch_id'],batches.iloc[0].batch_id)
            self.assertEqual(r.ledger.claims[0]['event']['transfer_per_share'],'0.9989711')


if __name__ == '__main__':
    unittest.main(verbosity=2)
