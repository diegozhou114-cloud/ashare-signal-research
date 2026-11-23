"""Cash/share/tax conservation, refusal boundaries, and unchanged old paths."""
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
from unittest.mock import patch
import unittest

import pandas as pd

import physical_replay_v44 as current
import test_physical_replay_v37 as old_tests
from mixed_settlement_v37 import MixedSimulationLedger, validate_mixed
from transfer_settlement_v44 import TransferSimulationLedger, validate_transfer

SYMBOL = old_tests.SYMBOL


def transfer(**extra):
    return old_tests.mixed(bonus_per_share='0', transfer_per_share='.5', cash_per_share='.58',
        announced_net_cash_per_share='.551', announced_short_supplement_per_old_share='.087',
        announced_medium_supplement_per_old_share='.029', source_review_sha256='b'*64,
        zero_bonus_certification=dict(method='EXPLICIT_PLAN_ZERO_WITH_UNAMENDED_ADOPTION_AND_MATCHING_IMPLEMENTATION',
            annual_source_id='annual', adoption_source_id='agm', implementation_source_id='implementation',
            source_review_sha256='b'*64)) | extra


class ExistingPolicyCases(old_tests.ExistingPolicyCases):
    def setUp(self):
        self.switch = patch.object(old_tests, 'current', current)
        self.switch.start()
        super().setUp()

    def tearDown(self):
        super().tearDown()
        self.switch.stop()


class ExistingMixedCases(old_tests.MixedCases):
    def setUp(self):
        self.patches = [patch.object(old_tests, 'current', current),
                        patch.object(old_tests, 'MixedSimulationLedger', TransferSimulationLedger)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()


class TransferCases(unittest.TestCase):
    def prepare(self, event=None, cash=()):
        l = TransferSimulationLedger(10000, old_tests.days(), cash, [event or transfer()])
        for i, day in enumerate(old_tests.days()[:6]):
            l.on_open(day)
            if i == 0:
                l.buy(SYMBOL, 700, 9)
            guard = l.scope_guard(day, 'RECORD_CLOSE')
            if guard:
                return l, guard
            l.on_close()
        return l, None

    def test_transfer_cash_and_tax_conserve_economic_value(self):
        l, guard = self.prepare()
        self.assertIsNone(guard)
        l.on_open('2013-04-16')
        credit = l.new_credits[0]
        self.assertEqual((credit['bonus_qty'], credit['transfer_qty'], credit['quantity']), (0, 350, 350))
        self.assertEqual(l.quantities(l.physical_lots)[SYMBOL], 1050)
        self.assertIsNone(l.tax_lots[-1]['acquired'])
        self.assertTrue(l.tax_lots[-1]['tax_age_unknown'])
        l.on_close()
        self.assertEqual(l.cash, D('4085.70'))
        self.assertEqual(l.claims[0]['gross'], D('406'))
        self.assertEqual(l.claims[0]['upfront_tax'], D('20.30'))
        self.assertEqual(l.tax_reserve(), D('60.90'))
        self.assertEqual(l.snapshot({SYMBOL:6})['nav_cny'], '10324.80')
        l.on_open('2013-04-17')
        l.sell(SYMBOL, 1050, 6)
        l.on_close(); l.simulate_tax_debit()
        self.assertEqual(l.cash, D('10324.80'))
        self.assertEqual(l.claims[0]['tax_paid'], D('60.90'))
        self.assertEqual(l.tax_reserve(), 0)
        self.assertEqual(l.tax_disposals[0]['quantity'], 700)
        self.assertEqual(l.quantities(l.tax_lots)[SYMBOL], 0)

    def test_missing_zero_chain_unknown_ratio_and_old_validator_reject(self):
        for terms in [dict(zero_bonus_certification=None), dict(bonus_per_share=None),
                      dict(bonus_per_share='.1'), dict(source_review_sha256='c'*64),
                      dict(primary_verified=False), dict(primary_sha256='bad')]:
            with self.subTest(terms=terms), self.assertRaises(ValueError):
                TransferSimulationLedger(10000, old_tests.days(), [], [transfer(**terms)])
        with self.assertRaises(ValueError):
            validate_mixed(transfer())

    def test_missing_credit_listing_payment_and_late_announcement_reject(self):
        for terms in [dict(credit_date=None), dict(credit_date='2013-04-17'),
                      dict(first_trading_date='2013-04-17'), dict(pay_date='2013-04-17'),
                      dict(announcement_date='2013-04-16')]:
            with self.subTest(terms=terms), self.assertRaises(ValueError):
                validate_transfer(transfer(**terms))

    def test_fractional_transfer_is_not_rounded(self):
        _, guard = self.prepare(transfer(transfer_per_share='.5001'))
        self.assertEqual(guard['reason'], 'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')

    def test_partial_sale_and_same_day_rebuy_reject(self):
        l, _ = self.prepare(); l.on_open('2013-04-16')
        before = deepcopy((l.cash, l.physical_lots))
        with self.assertRaisesRegex(ValueError, 'PARTIAL'):
            l.sell(SYMBOL, 100, 6)
        self.assertEqual((l.cash, l.physical_lots), before)
        l.sell(SYMBOL, 1050, 6)
        with self.assertRaisesRegex(ValueError, 'SAME_DAY_REBUY'):
            l.buy(SYMBOL, 100, 6)
        l.on_close(); l.simulate_tax_debit()
        self.assertEqual(l.cash, D('10324.80'))

    def test_credit_cannot_sell_before_verified_listing(self):
        l, _ = self.prepare(); l.on_open('2013-04-16')
        l.physical_lots[-1]['first_trading_date'] = '2013-04-17'
        with self.assertRaisesRegex(ValueError, 'listing clock'):
            l.sell(SYMBOL, 1050, 6)

    def test_unknown_new_share_tax_age_blocks_another_entitlement(self):
        e = old_tests.baseline.event(record='2013-04-17', ex='2013-04-18', pay='2013-04-18',
            announced_net_cash_per_share='.95', announced_short_supplement_per_old_share='.15')
        e['announcement_date'] = '2013-04-01'
        l, _ = self.prepare(cash=[e]); l.on_open('2013-04-16'); l.on_close()
        self.assertEqual(l.scope_guard('2013-04-17', 'RECORD_CLOSE')['reason'],
                         'NEW_SHARE_TAX_AGE_REQUIRED_FOR_ANOTHER_RECORD')

    def test_original_tax_age_cannot_cross_short_band(self):
        l, _ = self.prepare()
        self.assertIsNone(l.scope_guard('2013-05-08', 'PRE_OPEN'))
        self.assertEqual(l.scope_guard('2013-05-09', 'PRE_OPEN')['reason'],
                         'MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN')

    def test_old_ledger_state_is_identical_with_old_terms(self):
        ledgers = [kind(10000, old_tests.days(), [], [old_tests.mixed()])
                   for kind in [MixedSimulationLedger, TransferSimulationLedger]]
        for l in ledgers:
            old_tests.MixedCases().prepare(l)
            l.on_open('2013-04-16'); l.sell(SYMBOL, 1400, 5)
            l.on_close(); l.simulate_tax_debit()
        self.assertEqual(ledgers[0].__dict__.keys(), ledgers[1].__dict__.keys())
        for key, value in ledgers[0].__dict__.items():
            other = ledgers[1].__dict__[key]
            if isinstance(value, pd.Index):
                pd.testing.assert_index_equal(value, other)
            else:
                self.assertEqual(value, other, key)

    def test_transfer_replay_links_credit_to_original_economic_batch(self):
        days, bars, scores, catalog = old_tests.MixedCases().fixture()
        bars.loc[bars.index >= '2013-04-16', ['raw_open', 'raw_close']] = 6
        r = current.PhysicalReplay(days, scores.iloc[:1], 'asr', 5, {SYMBOL:bars}, catalog, [],
                                   mixed_events=[transfer()])
        summary, _, orders, batches, _ = r.run()
        self.assertIsNone(summary['first_interruption'])
        self.assertEqual(D(str(orders.iloc[0].filled_qty))*D('1.5'), D(str(orders.iloc[1].filled_qty)))
        self.assertEqual(r.ledger.claims[0]['economic_batch_id'], batches.iloc[0].batch_id)
        self.assertTrue(r.ledger.claims[0]['paid'])

    def test_all_six_adapters_match_independent_source_unit_transcription(self):
        import json
        from run_asr_physical_v44 import new_events, PUB
        review = json.loads((PUB/'source_review.json').read_text())
        actual = new_events(review)
        expected = [
            (0, '.30', '0', '0', '.285', '.045', '.015'),
            (1, '.58', '0', '.5', '.551', '.087', '.029'),
            (2, '.05', '0', '0', '.0475', '.0075', '.0025'),
            (3, '.05', '0', '.2', '.0475', '.0075', '.0025'),
            (17, '.05', '.2', '.5', '.0375', '.0375', '.0125'),
            (19, '.11', '0', '0', '.1045', '.0165', '.0055')]
        keys = ['cash_per_share', 'bonus_per_share', 'transfer_per_share', 'announced_net_cash_per_share',
                'announced_short_supplement_per_old_share', 'announced_medium_supplement_per_old_share']
        self.assertEqual([e['source_index'] for e in actual], [row[0] for row in expected])
        for e, row in zip(actual, expected):
            self.assertEqual([D(e[k]) for k in keys], [D(v) for v in row[1:]])

    def test_executor_only_changes_header_and_ledger_import(self):
        root = Path(__file__).resolve().parent
        expected = (root/'physical_replay_v37.py').read_text().replace(
            '# v37: v36 policy preserved; literal mixed short-domain settlement added.',
            '# v44: v37 executor preserved; explicit zero-bonus cash/transfer ledger.').replace(
            'from mixed_settlement_v37 import MixedSimulationLedger as SimulationLedger',
            'from transfer_settlement_v44 import TransferSimulationLedger as SimulationLedger')
        self.assertEqual((root/'physical_replay_v44.py').read_text(), expected)


if __name__ == '__main__':
    unittest.main(verbosity=2)
