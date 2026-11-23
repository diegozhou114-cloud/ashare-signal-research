"""Hand-calculated modern cash/share/tax cases and material scope failures."""
from copy import deepcopy
from decimal import Decimal as D
import unittest

import pandas as pd

from derived_rights_settlement_v129 import audited_events as prior_events
from derived_rights_settlement_v137 import DerivedRightsLedger, audited_events, new_events, validate_new


class ModernTransferTests(unittest.TestCase):
    def prepare(self, event, quantity=1000):
        record = pd.Timestamp(event['record_date'])
        days = pd.bdate_range(record - pd.Timedelta(days=10), periods=45)
        ledger = DerivedRightsLedger(200000, days, [], [event])
        for i, day in enumerate(days[days <= record]):
            ledger.on_open(day)
            if not i: ledger.buy(event['symbol'], quantity, 10)
            guard = ledger.scope_guard(day, 'RECORD_CLOSE')
            if guard: return ledger, guard
            ledger.on_close()
        return ledger, None

    def test_hand_calculated_issuer_cash_transfer_and_short_tax(self):
        scenarios = {'sz002001': (1700, 700, 140, 6, 200760), 'sz002044': (1200, 50, 10, 9, 200840)}
        for e in new_events():
            with self.subTest(symbol=e['symbol']):
                qty, cash, tax, price, ending = scenarios[e['symbol']]
                ledger, guard = self.prepare(e); self.assertIsNone(guard)
                self.assertEqual(ledger.claims[0]['upfront_tax'], 0)
                self.assertEqual(ledger.claims[0]['net_cash'], cash)
                ledger.on_open(e['ex_date'])
                self.assertEqual(ledger.cash, 190000)  # cash dividend pays conservatively at close
                self.assertEqual(ledger.available_cash(), 190000 - tax)
                self.assertEqual(ledger.quantities(ledger.physical_lots)[e['symbol']], qty)
                self.assertEqual(ledger.new_credits[0]['bonus_qty'], 0)
                self.assertEqual(ledger.new_credits[0]['transfer_qty'], qty - 1000)
                self.assertTrue(ledger.tax_lots[-1]['tax_age_unknown'])
                self.assertIsNone(ledger.tax_lots[-1]['acquired'])
                self.assertIsNone(ledger.scope_guard(e['ex_date'], 'PRE_OPEN'))
                ledger.sell(e['symbol'], qty, price)
                ledger.on_close(); ledger.simulate_tax_debit()
                self.assertEqual(ledger.cash, ending)
                self.assertEqual(ledger.claims[0]['gross'], cash)
                self.assertEqual(ledger.claims[0]['tax_paid'], tax)
                self.assertEqual(ledger.claims[0]['remaining_qty'], 0)
                self.assertEqual(ledger.tax_reserve(), 0)
                self.assertFalse(any(ledger.quantities(ledger.physical_lots).values()))

    def test_fractional_allocation_remains_unknown(self):
        for e in new_events():
            days = pd.bdate_range(pd.Timestamp(e['record_date']) - pd.Timedelta(days=10), periods=45)
            ledger = DerivedRightsLedger(200000, days, [], [e])
            # Isolate a pre-existing odd custody balance for the scope guard.
            # The order API correctly rejects a fresh 101-share purchase.
            acquired = pd.Timestamp(e['record_date']) - pd.Timedelta(days=1)
            ledger.physical_lots = [dict(symbol=e['symbol'], acquired=acquired, quantity=101)]
            ledger.tax_lots = [dict(id=0, symbol=e['symbol'], acquired=acquired, quantity=101)]
            guard = ledger.scope_guard(e['record_date'], 'RECORD_CLOSE')
            self.assertEqual(guard['reason'], 'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')
            self.assertEqual(ledger.claims, [])
            self.assertFalse(e['individual_fractional_allocation_verified'])

    def test_partial_sale_rebuy_and_natural_month_guards_survive(self):
        for e in new_events():
            ledger, guard = self.prepare(e); self.assertIsNone(guard)
            ledger.on_open(e['ex_date'])
            before = deepcopy((ledger.cash, ledger.physical_lots, ledger.claims))
            with self.assertRaisesRegex(ValueError, 'PARTIAL'): ledger.sell(e['symbol'], 100, 5)
            self.assertEqual((ledger.cash, ledger.physical_lots, ledger.claims), before)
            boundary = ledger.tax_lots[0]['acquired'] + pd.DateOffset(months=1)
            self.assertIsNone(ledger.scope_guard(boundary, 'PRE_OPEN'))
            self.assertEqual(ledger.scope_guard(boundary + pd.Timedelta(days=1), 'PRE_OPEN')['reason'], 'MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN')
            qty = ledger.quantities(ledger.physical_lots)[e['symbol']]
            ledger.sell(e['symbol'], qty, 5)
            with self.assertRaisesRegex(ValueError, 'SAME_DAY_REBUY'): ledger.buy(e['symbol'], 100, 5)

    def test_new_share_tax_age_cannot_support_another_record(self):
        e = new_events()[0]; ledger, guard = self.prepare(e); self.assertIsNone(guard)
        ledger.on_open(e['ex_date'])
        # A synthetic second record probes only the inherited guard, not a
        # claimed issuer event or a historical market-return experiment.
        ledger.events.append(dict(e, event_id='UNIT_TEST_SECOND_RECORD', record_date=e['ex_date']))
        self.assertEqual(ledger.scope_guard(e['ex_date'], 'RECORD_CLOSE')['reason'], 'NEW_SHARE_TAX_AGE_REQUIRED_FOR_ANOTHER_RECORD')

    def test_exact_source_payload_required_and_cash_path_rejected(self):
        self.assertEqual(audited_events()[:6], prior_events())
        self.assertEqual(len(audited_events()), 8)
        for e in new_events():
            self.assertEqual(validate_new(e), e)
            for field, value in [('announced_net_cash_per_share', '.01'), ('announced_short_supplement_per_old_share', '.123'),
                ('bonus_per_share', '.1'), ('credit_date', '2018-01-01'), ('original_signal_pit_available', True),
                ('actual_cash_credit_verified', True), ('new_share_tax_age_verified', True)]:
                b = deepcopy(e); b[field] = value
                with self.assertRaises(ValueError): validate_new(b)
            days = pd.bdate_range(pd.Timestamp(e['record_date']) - pd.Timedelta(days=10), periods=45)
            with self.assertRaisesRegex(ValueError, 'pure-cash'): DerivedRightsLedger(200000, days, [e])
            with self.assertRaisesRegex(ValueError, 'Duplicate'): DerivedRightsLedger(200000, days, [], [e, e])
            bad_days = days[days != pd.Timestamp(e['ex_date'])]
            with self.assertRaisesRegex(ValueError, 'calendar'): DerivedRightsLedger(200000, bad_days, [], [e])


if __name__ == '__main__': unittest.main(verbosity=2)
