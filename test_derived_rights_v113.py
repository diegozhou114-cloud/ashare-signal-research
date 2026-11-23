"""Actual issuer coefficients, conservation, and retained settlement boundaries."""
from copy import deepcopy
from decimal import Decimal as D
import inspect
import json
from pathlib import Path
import unittest

import pandas as pd

from derived_rights_settlement_v113 import DerivedRightsLedger, audited_events, validate_derived
from mixed_settlement_v37 import validate_mixed
from transfer_settlement_v45 import TransferSimulationLedger, validate_transfer


class DerivedRightsTests(unittest.TestCase):
    def prepare(self, event, quantity=700, cash_events=()):
        days = pd.bdate_range(pd.Timestamp(event['record_date']) - pd.Timedelta(days=10), periods=45)
        ledger = DerivedRightsLedger(20000, days, cash_events, [event])
        for i, day in enumerate(days[days <= event['record_date']]):
            ledger.on_open(day)
            if not i:
                ledger.buy(event['symbol'], quantity, 10)
            self.assertIsNone(ledger.scope_guard(day, 'RECORD_CLOSE'))
            ledger.on_close()
        return ledger

    def test_both_actual_events_conserve_shares_cash_and_issuer_short_tax(self):
        for e in audited_events():
            with self.subTest(symbol=e['symbol']):
                l = self.prepare(e)
                symbol = e['symbol']
                l.on_open(e['ex_date'])
                bonus, transfer = 700 * D(e['bonus_per_share']), 700 * D(e['transfer_per_share'])
                self.assertEqual(l.new_credits[0]['bonus_qty'], int(bonus))
                self.assertEqual(l.new_credits[0]['transfer_qty'], int(transfer))
                self.assertEqual(l.quantities(l.physical_lots)[symbol], 700 + int(bonus + transfer))
                self.assertIsNone(l.tax_lots[-1]['acquired'])
                self.assertTrue(l.tax_lots[-1]['tax_age_unknown'])
                q = 700 + int(bonus + transfer)
                l.sell(symbol, q, 5)
                l.on_close()
                l.simulate_tax_debit()
                net, supplement = 700 * D(e['announced_net_cash_per_share']), 700 * D(e['announced_short_supplement_per_old_share'])
                self.assertEqual(l.cash, D(20000) - 7000 + q * 5 + net - supplement)
                self.assertEqual(l.claims[0]['net_cash'], net)
                self.assertEqual(l.claims[0]['tax_paid'], supplement)
                self.assertEqual(l.claims[0]['gross'], 700 * D(e['cash_per_share']))
                self.assertEqual(l.tax_reserve(), 0)
                self.assertFalse(any(l.quantities(l.physical_lots).values()))
                self.assertFalse(any(l.quantities(l.tax_lots).values()))

    def test_old_validators_continue_to_reject_derived_zero_events(self):
        for e in audited_events():
            with self.assertRaises(ValueError):
                validate_mixed(e)
            with self.assertRaises(ValueError):
                validate_transfer(e)

    def test_changed_terms_provenance_dates_or_literal_flags_are_rejected(self):
        for key, value in [('cash_per_share', '0'), ('credit_date', '2099-01-01'),
                           ('symbol', 'sh600000'), ('primary_sha256', 'a' * 64),
                           ('literal_mixed_coefficients', False), ('actual_tax_debit_verified', True)]:
            e = deepcopy(audited_events()[0]); e[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_derived(e)
        e = deepcopy(audited_events()[0]); e['derived_zero_component']['literal_zero'] = True
        with self.assertRaises(ValueError):
            validate_derived(e)

    def test_fractional_shares_remain_unknown_before_record_commit(self):
        e = audited_events()[0]
        l = DerivedRightsLedger(20000, pd.bdate_range('2013-05-20', periods=20), [], [e])
        for day in pd.bdate_range('2013-05-20', '2013-05-27'):
            l.on_open(day)
            if day == pd.Timestamp('2013-05-20'):
                l.buy(e['symbol'], 700, 10)
                # A deliberately constructed odd-share state tests the guard;
                # this is not a permitted round-lot purchase or market evidence.
                l.physical_lots[0]['quantity'] += 1
                l.cash -= 10
            guard = l.scope_guard(day, 'RECORD_CLOSE')
            if day == pd.Timestamp(e['record_date']):
                self.assertEqual(guard['reason'], 'MIXED_FRACTIONAL_ALLOCATION_UNKNOWN')
                self.assertEqual(l.claims, [])
            else:
                self.assertIsNone(guard); l.on_close()

    def test_partial_sale_and_same_day_rebuy_remain_rejected(self):
        for e in audited_events():
            l = self.prepare(e); l.on_open(e['ex_date'])
            before = (l.cash, deepcopy(l.physical_lots), deepcopy(l.claims))
            with self.assertRaisesRegex(ValueError, 'PARTIAL'):
                l.sell(e['symbol'], 100, 5)
            self.assertEqual((l.cash, l.physical_lots, l.claims), before)
            l.sell(e['symbol'], l.quantities(l.physical_lots)[e['symbol']], 5)
            with self.assertRaisesRegex(ValueError, 'SAME_DAY_REBUY'):
                l.buy(e['symbol'], 100, 5)

    def test_original_lot_leaving_short_domain_remains_blocked(self):
        for e in audited_events():
            l = self.prepare(e)
            acquired = l.tax_lots[0]['acquired']
            boundary = acquired + pd.DateOffset(months=1)
            self.assertIsNone(l.scope_guard(boundary, 'PRE_OPEN'))
            self.assertEqual(l.scope_guard(boundary + pd.Timedelta(days=1), 'PRE_OPEN')['reason'],
                             'MIXED_ORIGINAL_LOT_LEFT_SHORT_DOMAIN')

    def test_second_record_keeps_new_share_tax_age_unknown(self):
        e = audited_events()[0]
        next_record = (pd.Timestamp(e['ex_date']) + pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        next_ex = (pd.Timestamp(e['ex_date']) + pd.Timedelta(days=2)).strftime('%Y-%m-%d')
        cash = dict(event_id='constructed_later_cash_event', symbol=e['symbol'],
                    announcement_date=e['announcement_date'], record_date=next_record,
                    ex_date=next_ex, pay_date=next_ex, cash_per_share='1',
                    bonus_per_share='0', transfer_per_share='0', primary_verified=True,
                    primary_sha256='a' * 64, announced_net_cash_per_share='.95',
                    announced_short_supplement_per_old_share='.15')
        l = self.prepare(e, cash_events=[cash])
        l.on_open(e['ex_date']); l.on_close(); l.on_open(next_record)
        self.assertEqual(l.scope_guard(next_record, 'RECORD_CLOSE')['reason'],
                         'NEW_SHARE_TAX_AGE_REQUIRED_FOR_ANOTHER_RECORD')

    def test_duplicate_action_and_missing_calendar_rejected(self):
        e = audited_events()[0]
        days = pd.bdate_range('2013-05-20', periods=20)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            DerivedRightsLedger(20000, days, [], [e, e])
        with self.assertRaisesRegex(ValueError, 'calendar'):
            DerivedRightsLedger(20000, days[days != e['ex_date']], [], [e])

    def test_ordinary_t1_and_old_cash_only_ledger_path_unchanged(self):
        days = pd.bdate_range('2013-05-20', periods=20)
        a, b = DerivedRightsLedger(20000, days, []), TransferSimulationLedger(20000, days, [])
        for ledger in (a, b):
            ledger.on_open(days[0]); ledger.buy('sz002038', 700, 10)
            with self.assertRaisesRegex(ValueError, 'T\\+1'):
                ledger.sell('sz002038', 700, 10)
            ledger.on_close(); ledger.on_open(days[1]); ledger.sell('sz002038', 700, 10)
            ledger.on_close(); ledger.simulate_tax_debit()
        self.assertTrue(a.calendar.equals(b.calendar))
        self.assertEqual({k:v for k,v in a.__dict__.items() if k != 'calendar'},
                         {k:v for k,v in b.__dict__.items() if k != 'calendar'})

    def test_executor_and_input_extraction_preserve_existing_execution(self):
        root = Path(__file__).resolve().parent
        old = (root / 'physical_replay_v95.py').read_text()
        self.assertEqual((root / 'physical_replay_v113.py').read_text(), old.replace(
            'from transfer_settlement_v45 import TransferSimulationLedger as SimulationLedger',
            'from derived_rights_settlement_v113 import DerivedRightsLedger as SimulationLedger'))
        from asr_deferred_sleeves_v95a import execute as old_execute, no_trade_fact as old_fact
        from deferred_sleeve_v113 import execute, no_trade_fact
        self.assertEqual(inspect.getsource(execute), inspect.getsource(old_execute))
        self.assertEqual(inspect.getsource(no_trade_fact), inspect.getsource(old_fact))


if __name__ == '__main__':
    unittest.main(verbosity=2)
