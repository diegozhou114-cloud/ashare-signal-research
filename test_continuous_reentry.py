"""Regression coverage for a disposal and repurchase after a share distribution."""
from decimal import Decimal
import unittest

import pandas as pd

from mixed_settlement_v37 import MixedSimulationLedger
from research.replay_continuous_accounts import daily_net_reentry_ledger


class ContinuousReentryTests(unittest.TestCase):
    def test_whole_premium_transfer_keeps_each_original_tax_lot(self):
        sessions = pd.bdate_range('2013-07-01', '2013-08-12')
        symbol = 'sh600546'
        event = dict(event_id='verified_transfer_fixture', symbol=symbol,
                     record_date='2013-08-02', ex_date='2013-08-05',
                     credit_date='2013-08-05', first_trading_date='2013-08-07',
                     pay_date='2013-08-09', cash_per_share='0.30',
                     announced_net_cash_per_share='0.285', bonus_per_share='0',
                     transfer_per_share='1', announced_short_supplement_per_old_share='0.045',
                     announced_medium_supplement_per_old_share='0.015',
                     literal_mixed_coefficients=True, verified_legacy_whole_transfer=True)
        ledger = MixedSimulationLedger('200000', sessions, [])
        ledger.events.append(event)
        for session in sessions:
            day = session.date().isoformat()
            self.assertIsNone(ledger.scope_guard(session, 'PRE_OPEN'))
            ledger.on_open(session)
            if day == '2013-07-01':
                ledger.buy(symbol, 800, '10')
            if day == '2013-08-01':
                ledger.buy(symbol, 100, '10')
            if day == '2013-08-05':
                self.assertEqual([row['transfer_qty'] for row in ledger.new_credits], [800, 100])
            if day == '2013-08-07':
                ledger.sell(symbol, 1800, '5')
            self.assertIsNone(ledger.scope_guard(session, 'RECORD_CLOSE'))
            ledger.on_close()

        self.assertEqual([claim['locked_tax'] for claim in ledger.claims],
                         [Decimal('12.00'), Decimal('4.50')])
        self.assertEqual(ledger.tax_reserve(), Decimal('16.50'))
        payments = [row['cash_delta'] for row in ledger.receipts if row['kind'] == 'cash_dividend']
        self.assertEqual(sum(map(Decimal, payments)), Decimal('256.50'))

    def test_t_plus_one_uses_new_lot_and_tax_uses_daily_net(self):
        sessions = pd.bdate_range('2025-06-10', '2025-06-17')
        symbol = 'sh603323'
        event = dict(event_id='whole_share_fixture', symbol=symbol,
                     record_date='2025-06-11', ex_date='2025-06-12',
                     credit_date='2025-06-12', first_trading_date='2025-06-13',
                     pay_date='2025-06-12', cash_per_share='0.18',
                     announced_net_cash_per_share='0.18', bonus_per_share='0',
                     transfer_per_share='0.10', announced_short_supplement_per_old_share='0.036',
                     literal_mixed_coefficients=True)
        ledger = daily_net_reentry_ledger(MixedSimulationLedger)('200000', sessions, [])
        # These are the already-normalized terms accepted by the outer adapter.
        ledger.events.append(event)
        for session in sessions:
            ledger.on_open(session)
            if session == sessions[0]:
                ledger.buy(symbol, 1000, '10')
            if session == sessions[-1]:
                ledger.sell(symbol, 1100, '10')
                ledger.buy(symbol, 400, '10')
                with self.assertRaisesRegex(ValueError, r'T\+1'):
                    ledger.sell(symbol, 400, '10')
            ledger.on_close()

        claim, = ledger.claims
        self.assertEqual(ledger.quantities(ledger.physical_lots), {symbol: 400})
        tax_lots = ledger.tax_lots
        self.assertEqual([lot['quantity'] for lot in tax_lots], [300, 100])
        self.assertEqual(tax_lots[0]['acquired'], sessions[0])
        self.assertIsNone(tax_lots[1]['acquired'])
        self.assertEqual(claim['remaining_qty'], 300)
        self.assertEqual(claim['locked_tax'], Decimal('25.20'))
        self.assertEqual(ledger.tax_reserve(), Decimal('36.00'))
