"""Hand-calculated legacy/modern cash, natural-month tax and partial disposals."""
from copy import deepcopy
from decimal import Decimal as D
import unittest

import pandas as pd

from derived_rights_settlement_v137 import audited_events as prior_events
from derived_rights_settlement_v139 import DerivedRightsLedger, audited_events, new_events, validate_new


class JointZeroCashTests(unittest.TestCase):
    def setup_record(self, event):
        # Synthetic weekday calendar for accounting tests, not market evidence.
        record = pd.Timestamp(event['record_date'])
        days = pd.bdate_range(record - pd.Timedelta(days=10), record + pd.Timedelta(days=500))
        ledger = DerivedRightsLedger(200000, days, [event])
        for i, day in enumerate(days[days <= record]):
            ledger.on_open(day)
            if not i: ledger.buy(event['symbol'], 1000, 10)
            ledger.on_close()
        return ledger, days

    def test_source_legacy_and_modern_initial_cash_timing(self):
        for event in new_events():
            with self.subTest(regime=event['tax_regime']):
                ledger, days = self.setup_record(event); legacy = event['tax_regime'] == 'legacy'
                self.assertEqual(ledger.claims[0]['gross'], 50)
                self.assertEqual(ledger.claims[0]['upfront_tax'], D('2.50') if legacy else 0)
                self.assertEqual(ledger.claims[0]['net_cash'], D('47.50') if legacy else 50)
                ledger.on_open(event['ex_date'])
                self.assertEqual(ledger.cash, 190000)
                self.assertEqual(ledger.available_cash(), D('189992.50') if legacy else D('189990'))
                self.assertEqual(ledger.new_credits, [])
                self.assertNotIn('credit_date', event); self.assertNotIn('first_trading_date', event)
                self.assertFalse(event['literal_zero_components'])
                ledger.sell(event['symbol'], 1000, 10); ledger.on_close(); ledger.simulate_tax_debit()
                self.assertEqual(ledger.cash, 200040)
                self.assertEqual(ledger.claims[0]['tax_paid'], D('7.50') if legacy else 10)
                self.assertEqual(ledger.tax_reserve(), 0)

    def test_natural_medium_and_long_tax_periods(self):
        for event in new_events():
            for period in ('MEDIUM', 'LONG'):
                with self.subTest(regime=event['tax_regime'], period=period):
                    ledger, days = self.setup_record(event)
                    acquired = ledger.tax_lots[0]['acquired']
                    bound = acquired + (pd.DateOffset(months=2) if period == 'MEDIUM' else pd.DateOffset(years=1, days=10))
                    disposal = days[days >= bound][0]
                    for day in days[(days > event['record_date']) & (days <= disposal)]:
                        ledger.on_open(day)
                        if day == disposal: ledger.sell(event['symbol'], 1000, 10)
                        ledger.on_close(); ledger.simulate_tax_debit()
                    expected = D('200045') if period == 'MEDIUM' else (D('200047.50') if event['tax_regime'] == 'legacy' else D('200050'))
                    self.assertEqual(ledger.cash, expected)
                    self.assertEqual(ledger.tax_reserve(), 0)
                    self.assertFalse(any(ledger.quantities(ledger.physical_lots).values()))

    def test_partial_cash_disposals_are_allowed_and_tax_conserves(self):
        for event in new_events():
            ledger, days = self.setup_record(event)
            ledger.on_open(event['ex_date']); ledger.sell(event['symbol'], 400, 10)
            ledger.on_close(); ledger.simulate_tax_debit()
            self.assertEqual(ledger.claims[0]['remaining_qty'], 600)
            self.assertEqual(ledger.claims[0]['tax_paid'], 3 if event['tax_regime'] == 'legacy' else 4)
            next_day = days[days.get_loc(pd.Timestamp(event['ex_date'])) + 1]
            ledger.on_open(next_day); ledger.sell(event['symbol'], 600, 10)
            ledger.on_close(); ledger.simulate_tax_debit()
            self.assertEqual(ledger.cash, 200040)
            self.assertEqual(ledger.tax_reserve(), 0)

    def test_exact_proof_payload_only_and_prior_events_preserved(self):
        self.assertEqual(audited_events()[:8], prior_events())
        self.assertEqual(len(audited_events()), 10)
        for event in new_events():
            self.assertEqual(validate_new(event), event)
            for key, value in [('bonus_per_share', '.1'), ('cash_per_share', '.06'),
                ('literal_zero_components', True), ('original_signal_pit_available', True),
                ('actual_cash_credit_verified', True), ('credit_date', event['ex_date'])]:
                b = deepcopy(event); b[key] = value
                with self.assertRaises(ValueError): validate_new(b)
            b = deepcopy(event); b['derived_zero_components']['offsetting_capital_change_terms_found'] = ['注销']
            with self.assertRaises(ValueError): validate_new(b)
            days = pd.bdate_range(pd.Timestamp(event['record_date']) - pd.Timedelta(days=10), periods=45)
            with self.assertRaisesRegex(ValueError, 'share-credit'): DerivedRightsLedger(200000, days, [], [event])
            with self.assertRaisesRegex(ValueError, 'Duplicate'): DerivedRightsLedger(200000, days, [event, event])
            with self.assertRaisesRegex(ValueError, 'calendar'): DerivedRightsLedger(200000, days[days != pd.Timestamp(event['ex_date'])], [event])


if __name__ == '__main__': unittest.main(verbosity=2)
