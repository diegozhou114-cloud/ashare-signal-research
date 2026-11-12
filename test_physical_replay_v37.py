"""700-old-share arithmetic and explicit mixed-action domain counterexamples."""
from decimal import Decimal as D
from unittest.mock import patch
import unittest

import pandas as pd

import physical_replay_v37 as current
import test_physical_replay_v35 as baseline
from mixed_settlement_v37 import MixedSimulationLedger, validate_mixed

SYMBOL = baseline.SYMBOL


def mixed(**extra):
    return dict(event_id='mixed2013', symbol=SYMBOL, announcement_date='2013-04-01',
        record_date='2013-04-15', ex_date='2013-04-16', pay_date='2013-04-16',
        credit_date='2013-04-16', first_trading_date='2013-04-16', cash_per_share='.2',
        bonus_per_share='.2', transfer_per_share='.8', announced_net_cash_per_share='.18',
        announced_short_supplement_per_old_share='.06', announced_medium_supplement_per_old_share='.02',
        primary_verified=True, primary_sha256='a'*64, literal_mixed_coefficients=True) | extra


def days():
    return pd.bdate_range('2013-04-08', periods=28)


def ledger(extra_events=(), **terms):
    return MixedSimulationLedger(10000, days(), list(extra_events), [mixed(**terms)])


class ExistingPolicyCases(baseline.PhysicalReplayTests):
    def setUp(self):
        names = ['PhysicalReplay', 'SimulationLedger', 'buy_quantity', 'opening_guard', 'order_fees', 'rank_signals']
        self.patches = [patch.object(baseline, n, getattr(current, n)) for n in names]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()


class MixedCases(unittest.TestCase):
    def prepare(self, item=None):
        l = item or ledger()
        for i, day in enumerate(days()[:6]):
            l.on_open(day)
            if not i:
                l.buy(SYMBOL, 700, 10)
            self.assertIsNone(l.scope_guard(day, 'RECORD_CLOSE'))
            l.on_close()
        return l

    def test_seven_hundred_original_shares_credit_cash_tax_and_sale_conserve_nav(self):
        l = self.prepare()
        self.assertEqual(l.claims[0]['original_qty'], 700)
        l.on_open('2013-04-16')
        credit = l.new_credits[0]
        self.assertEqual((credit['bonus_qty'], credit['transfer_qty']), (140, 560))
        self.assertEqual(l.quantities(l.physical_lots)[SYMBOL], 1400)
        self.assertIsNone(l.tax_lots[-1]['acquired'])
        self.assertTrue(l.tax_lots[-1]['tax_age_unknown'])
        l.on_close()
        snap = l.snapshot({SYMBOL:5})
        self.assertEqual(l.cash, D('3126'))
        self.assertEqual(l.claims[0]['upfront_tax'], D('14'))
        self.assertEqual(l.tax_reserve(), D('42'))
        self.assertEqual(snap['nav_cny'], '10084.00')
        l.on_open('2013-04-17')
        l.sell(SYMBOL, 1400, 5)
        l.on_close()
        l.simulate_tax_debit()
        self.assertEqual(l.cash, D('10084'))
        self.assertEqual(l.claims[0]['tax_paid'], D('42'))
        self.assertEqual(l.tax_reserve(), 0)
        self.assertEqual(l.quantities(l.tax_lots)[SYMBOL], 0)
        self.assertEqual(l.tax_disposals[0]['quantity'], 700)
        self.assertFalse(any('receipt_id' in r for r in l.receipts))

    def test_listed_credit_can_sell_on_ex_day_but_ordinary_t1_cannot(self):
        l = self.prepare()
        l.on_open('2013-04-16')
        l.sell(SYMBOL, 1400, 5)
        l.on_close()
        l.simulate_tax_debit()
        self.assertEqual(l.cash, D('10084'))
        plain = MixedSimulationLedger(10000, days(), [])
        plain.on_open(days()[0])
        plain.buy(SYMBOL, 100, 10)
        with self.assertRaisesRegex(ValueError, 'T\\+1'):
            plain.sell(SYMBOL, 100, 10)

    def test_partial_liquidation_rejects_before_cash_or_lots_change(self):
        l = self.prepare()
        l.on_open('2013-04-16')
        before = l.cash
        with self.assertRaisesRegex(ValueError, 'PARTIAL'):
            l.sell(SYMBOL, 100, 5)
        self.assertEqual(l.cash, before)
        self.assertEqual(l.quantities(l.physical_lots)[SYMBOL], 1400)

    def test_same_day_rebuy_is_explicitly_outside_scope(self):
        l = self.prepare()
        l.on_open('2013-04-16')
        l.sell(SYMBOL, 1400, 5)
        with self.assertRaisesRegex(ValueError, 'SAME_DAY_REBUY'):
            l.buy(SYMBOL, 100, 5)

    def test_fractional_allocation_stays_unknown_at_record(self):
        l = ledger(bonus_per_share='.2001')
        for i, day in enumerate(days()[:6]):
            l.on_open(day)
            if not i:
                l.buy(SYMBOL, 700, 10)
            reason = l.scope_guard(day, 'RECORD_CLOSE')
            if i == 5:
                self.assertEqual(reason['reason'], 'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')
                break
            l.on_close()

    def test_second_record_needs_unknown_new_share_age(self):
        e = baseline.event(record='2013-04-17', ex='2013-04-18', pay='2013-04-18',
            announced_net_cash_per_share='.95', announced_short_supplement_per_old_share='.15')
        e['announcement_date'] = '2013-04-01'
        l = self.prepare(ledger([e]))
        l.on_open('2013-04-16'); l.on_close()
        l.on_open('2013-04-17')
        self.assertEqual(l.scope_guard(l.day, 'RECORD_CLOSE')['reason'], 'NEW_SHARE_TAX_AGE_REQUIRED_FOR_ANOTHER_RECORD')

    def test_month_boundary_is_blocked_before_unknown_domain(self):
        l = self.prepare()
        self.assertIsNone(l.scope_guard('2013-05-08', 'PRE_OPEN'))
        self.assertEqual(l.scope_guard('2013-05-09', 'PRE_OPEN')['reason'], 'MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN')

    def test_resolved_mixed_claim_does_not_block_later_calendar(self):
        l = self.prepare()
        for day in days()[6:]:
            self.assertIsNone(l.scope_guard(day, 'PRE_OPEN'))
            l.on_open(day)
            if day == pd.Timestamp('2013-04-16'):
                l.sell(SYMBOL, 1400, 5)
            l.on_close(); l.simulate_tax_debit()
            self.assertEqual(l.snapshot({SYMBOL:5})['nav_cny'], '10084.00')

    def test_credit_clock_and_missing_coefficients_rejected(self):
        for override in [dict(pay_date='2013-04-17'), dict(credit_date='2013-04-17'),
                         dict(announced_net_cash_per_share=None), dict(primary_verified=False),
                         dict(primary_sha256='bad')]:
            with self.assertRaises(ValueError):
                validate_mixed(mixed(**override))

    def test_mixed_event_is_not_admitted_as_pure_cash(self):
        from physical_replay_v36 import SimulationLedger
        with self.assertRaisesRegex(ValueError, 'pure cash'):
            SimulationLedger(10000, days(), [mixed()])

    def fixture(self):
        d, b, scores, _ = baseline.fixture(18)
        b.index = pd.bdate_range('2013-04-08', periods=18)
        scores.date = b.index[::5]
        b.loc[b.index >= '2013-04-16', ['raw_open','raw_close']] = 5
        e = mixed()
        c = pd.DataFrame([dict(symbol=SYMBOL, record_date=e['record_date'], ex_date=e['ex_date'])])
        return b.index, b, scores, c

    def test_replay_keeps_economic_batch_and_new_share_quantity(self):
        d, b, scores, catalog = self.fixture()
        r = current.PhysicalReplay(d, scores.iloc[:1], 'asr', 5, {SYMBOL:b}, catalog, [], mixed_events=[mixed()])
        result = r.run()
        self.assertIsNone(result[0]['first_interruption'])
        self.assertEqual(result[2].iloc[0].filled_qty*2, result[2].iloc[1].filled_qty)
        self.assertEqual(result[3].iloc[0].attributed_event_claims, 1)
        self.assertEqual(r.ledger.new_credits, [])
        self.assertEqual(r.ledger.claims[0]['economic_batch_id'], result[3].iloc[0].batch_id)
        self.assertTrue(r.ledger.claims[0]['paid'])

    def test_future_prices_do_not_change_mixed_earlier_execution(self):
        d, b, scores, catalog = self.fixture()
        a = current.PhysicalReplay(d, scores.iloc[:1], 'asr', 5, {SYMBOL:b}, catalog, [], mixed_events=[mixed()]).run()
        changed = b.copy()
        changed.loc[d[10]:, ['raw_open','raw_close','open','close','amount']] *= 1.5
        c = current.PhysicalReplay(d, scores.iloc[:1], 'asr', 5, {SYMBOL:changed}, catalog, [], mixed_events=[mixed()]).run()
        for kind in [1,2]:
            pd.testing.assert_frame_equal(a[kind], c[kind])


if __name__ == '__main__':
    unittest.main(verbosity=2)
