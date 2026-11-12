"""Independent small cash/share examples and causal execution counterexamples."""
from decimal import Decimal as D
import unittest

import pandas as pd

from physical_replay_v35 import (PhysicalReplay, SimulationLedger, buy_quantity,
                                 opening_guard, order_fees, rank_signals)


SYMBOL = 'sh600000'


def event(record='2024-01-04', ex='2024-01-05', pay='2024-01-10', **extra):
    return dict(event_id=ex, symbol=SYMBOL, announcement_date='2023-12-01',
        record_date=record, ex_date=ex, pay_date=pay, cash_per_share='1',
        bonus_per_share='0', transfer_per_share='0', primary_verified=True,
        primary_sha256='a'*64, **extra)


def fixture(periods=18):
    days = pd.bdate_range('2024-01-02', periods=periods)
    b = pd.DataFrame(dict(date=days, raw_open=10., raw_close=10., open=10., close=10.,
        amount=100000000., source_row_valid=True, candidate_interval=True,
        is_st=False, is_suspended=False, pit_eligible=None)).set_index('date')
    scores = pd.DataFrame(dict(date=days[::5], symbol=SYMBOL, asr=1.))
    catalog = pd.DataFrame(columns=['symbol', 'record_date', 'ex_date', 'action_type_v13'])
    return days, b, scores, catalog


class PhysicalReplayTests(unittest.TestCase):
    def test_minimum_commission_rounded_buy_budget(self):
        self.assertEqual(buy_quantity('2024-01-02', '10', '1000'), 0)
        self.assertEqual(buy_quantity('2024-01-02', '10', '1005.01'), 100)
        self.assertEqual(order_fees('2024-01-02', 'buy', '1000')['total'], D('5.01'))

    def test_dated_stamp_and_transfer_boundary(self):
        self.assertEqual(order_fees('2023-08-25', 'sell', 10000)['stamp'], D('10'))
        self.assertEqual(order_fees('2023-08-28', 'sell', 10000)['stamp'], D('5'))
        self.assertEqual(order_fees('2022-04-28', 'buy', 10000)['transfer'], D('.20'))
        self.assertEqual(order_fees('2022-04-29', 'buy', 10000)['transfer'], D('.10'))
        self.assertTrue(order_fees('2013-01-04', 'buy', 10000)['pre2015_transfer_unverified_scenario'])

    def test_t1_partial_and_odd_lot_rejection(self):
        days, _, _, _ = fixture()
        ledger = SimulationLedger(10000, days, [])
        ledger.on_open(days[0]); ledger.buy(SYMBOL, 200, 10)
        with self.assertRaisesRegex(ValueError, r'T\+1'):
            ledger.sell(SYMBOL, 100, 10)
        ledger.on_close(); ledger.on_open(days[1])
        with self.assertRaises(ValueError):
            ledger.sell(SYMBOL, 50, 10)
        ledger.sell(SYMBOL, 100, 10); ledger.on_close()
        self.assertEqual(ledger.quantities(ledger.physical_lots)[SYMBOL], 100)
        self.assertEqual(ledger.cash, D('9000'))

    def test_payment_after_sale_tax_debit_conserves_nav(self):
        days, _, _, _ = fixture()
        ledger = SimulationLedger(10000, days, [event()])
        snaps = {}
        for day in days[:7]:
            ledger.on_open(day)
            if day == days[0]: ledger.buy(SYMBOL, 100, 10)
            if day == pd.Timestamp('2024-01-08'): ledger.sell(SYMBOL, 100, 9)
            ledger.on_close(); ledger.simulate_tax_debit()
            snaps[str(day.date())] = ledger.snapshot({SYMBOL: 9 if day >= pd.Timestamp('2024-01-05') else 10})
        self.assertEqual(snaps['2024-01-08']['cash'], '9900.00')
        self.assertEqual(snaps['2024-01-08']['dividend_receivable'], '100.00')
        self.assertEqual(snaps['2024-01-08']['nav_cny'], '9980.00')
        self.assertEqual(snaps['2024-01-10']['cash'], '9980.00')
        self.assertEqual(snaps['2024-01-10']['nav_cny'], '9980.00')
        debits = [r for r in ledger.receipts if r['kind'] == 'SIMULATED_TAX_DEBIT']
        self.assertEqual(sum(D(r['cash_delta']) for r in debits), D('-20'))
        self.assertTrue(all('receipt_id' not in r for r in debits))

    def test_partial_sale_rebuy_keeps_daily_net_fifo(self):
        days, _, _, _ = fixture()
        ledger = SimulationLedger(10000, days, [event(pay='2024-01-05')])
        for i, day in enumerate(days[:6]):
            ledger.on_open(day)
            if i == 0: ledger.buy(SYMBOL, 200, 10)
            if i == 4:
                ledger.sell(SYMBOL, 200, 9); ledger.buy(SYMBOL, 100, 9)
            ledger.on_close(); ledger.simulate_tax_debit()
        claim = ledger.claims[0]
        self.assertEqual(claim['remaining_qty'], 100)
        self.assertEqual(claim['locked_tax'], D('20'))
        self.assertEqual(ledger.tax_lots[0]['acquired'], days[0])
        self.assertEqual(ledger.physical_lots[-1]['acquired'], days[4])
        self.assertEqual(ledger.tax_reserve(), D('20'))

    def test_two_dividends_have_separate_claims(self):
        days, _, _, _ = fixture()
        events = [event(pay='2024-01-05'), event(record='2024-01-08', ex='2024-01-09', pay='2024-01-10')]
        ledger = SimulationLedger(10000, days, events)
        for i, day in enumerate(days[:7]):
            ledger.on_open(day)
            if i == 0: ledger.buy(SYMBOL, 100, 10)
            if i == 5: ledger.sell(SYMBOL, 100, 8)
            ledger.on_close(); ledger.simulate_tax_debit()
        self.assertEqual(len(ledger.claims), 2)
        self.assertEqual(sum(c['tax_paid'] for c in ledger.claims), D('40'))
        self.assertEqual(ledger.cash, D('9960'))

    def test_insufficient_cash_tax_is_liability_not_negative_cash(self):
        days, _, _, _ = fixture()
        ledger = SimulationLedger(1000, days, [event(pay='2024-01-05')])
        for i, day in enumerate(days[:4]):
            ledger.on_open(day)
            if i == 0: ledger.buy(SYMBOL, 100, 10)
            ledger.on_close()
        # Isolate after-close insufficient-cash settlement from trading capacity.
        c = ledger.claims[0]; c['locked_tax'] = D('20'); c['remaining_qty'] = 0
        ledger.cash = D('5'); ledger.simulate_tax_debit()
        self.assertEqual(ledger.cash, 0)
        self.assertEqual(c['tax_paid'], D('5'))
        self.assertEqual(ledger.tax_reserve(), D('15'))

    def test_reserve_age_release_is_not_cash_refund(self):
        days = pd.bdate_range('2024-01-02', '2024-02-05')
        ledger = SimulationLedger(10000, days, [event(pay='2024-01-05')])
        for i, day in enumerate(days):
            ledger.on_open(day)
            if i == 0: ledger.buy(SYMBOL, 100, 10)
            ledger.on_close(); ledger.simulate_tax_debit()
        self.assertEqual(ledger.cash, D('9100'))
        self.assertEqual(ledger.tax_reserve(), D('10'))
        self.assertFalse(any(r['kind'] == 'SIMULATED_TAX_DEBIT' for r in ledger.receipts))

    def test_non_cash_magnitude_cannot_enter_cash_ledger(self):
        days, _, _, _ = fixture()
        e = event(); e['transfer_per_share'] = '.5'
        with self.assertRaisesRegex(ValueError, 'pure cash'):
            SimulationLedger(10000, days, [e])

    def test_exact_previous_session_capacity_and_not_current_amount(self):
        days, b, scores, catalog = fixture()
        b.loc[days[1], 'amount'] = 0
        base = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: b}, catalog, []).run()
        self.assertGreater(base[2].query('side == "buy"').iloc[0].filled_qty, 0)
        altered = b.copy(); altered.loc[days[0], 'amount'] = 0
        other = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: altered}, catalog, []).run()
        self.assertEqual(other[2].query('side == "buy"').iloc[0].filled_qty, 0)

    def test_suspension_delays_exit_without_terminal_liquidation(self):
        days, b, scores, catalog = fixture()
        b.loc[days[6:], 'is_suspended'] = True
        result = PhysicalReplay(days, scores.iloc[:1], 'asr', 5, {SYMBOL: b}, catalog, []).run()
        self.assertEqual(result[0]['physically_closed_batches'], 0)
        self.assertGreater(result[1].iloc[-1].overdue_batches, 0)
        self.assertTrue(result[2].query('side == "sell"').filled_qty.eq(0).all())

    def test_delayed_exit_can_sell_even_entry_ineligible(self):
        days, b, scores, catalog = fixture()
        b.loc[days[6], 'is_suspended'] = True
        b.loc[days[7:], 'pit_eligible'] = False
        result = PhysicalReplay(days, scores.iloc[:1], 'asr', 5, {SYMBOL: b}, catalog, []).run()
        self.assertEqual(result[3].iloc[0].exit_date, str(days[7].date()))

    def test_gap_uses_adjusted_open_no_intraday_path(self):
        days, b, _, _ = fixture()
        b.loc[days[1], 'raw_open'] = 9
        self.assertEqual(opening_guard(b, days[1], days[0], 'sell'), '')
        b.loc[days[1], 'open'] = 8.9
        self.assertEqual(opening_guard(b, days[1], days[0], 'sell'), 'DIRECTIONAL_OPENING_GAP')

    def test_cash_dividend_does_not_rebase_physical_quantity(self):
        days, b, scores, catalog = fixture()
        e = event(pay='2024-01-05')
        catalog = pd.DataFrame([dict(symbol=SYMBOL, record_date=e['record_date'], ex_date=e['ex_date'])])
        b.loc[b.index >= e['ex_date'], ['raw_open', 'raw_close']] = 9
        result = PhysicalReplay(days, scores.iloc[:1], 'asr', 5, {SYMBOL: b}, catalog, [e]).run()
        orders = result[2].query('filled_qty > 0')
        self.assertEqual(orders.iloc[0].filled_qty, orders.iloc[1].filled_qty)
        # 900 shares: entry9004.50+5.09; sale8095.95-9.13; dividend900-180.
        self.assertEqual(result[3].iloc[0].net_pnl_cny, '-202.77')

    def test_same_day_source_validation_cannot_censor_opening_fill(self):
        days, b, scores, catalog = fixture()
        base = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: b}, catalog, []).run()
        altered = b.copy(); altered.loc[days[1], 'source_row_valid'] = False
        changed = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: altered}, catalog, []).run()
        pd.testing.assert_frame_equal(base[2], changed[2])

    def test_claim_ownership_survives_sell_rebuy(self):
        days, b, scores, catalog = fixture(24)
        # Record at Jan4; Jan10 both strategy batches transition with net zero.
        e = event(pay='2024-01-11')
        catalog = pd.DataFrame([dict(symbol=SYMBOL, record_date=e['record_date'], ex_date=e['ex_date'])])
        replay = PhysicalReplay(days, scores.iloc[:2], 'asr', 5, {SYMBOL: b}, catalog, [e])
        result = replay.run()
        claim = replay.ledger.claims[0]
        self.assertEqual(claim['economic_batch_id'], replay.batches[0]['batch_id'])
        self.assertEqual(result[3].iloc[0].attributed_event_claims, 1)
        self.assertEqual(result[3].iloc[1].attributed_event_claims, 0)
        self.assertEqual(claim['remaining_qty'], 0)
        self.assertEqual(result[0]['financially_resolved_closed_prefix_batches'], 2)

    def test_unknown_event_interrupts_preserves_full_calendar_and_signals(self):
        days, b, scores, catalog = fixture()
        catalog = pd.DataFrame([dict(symbol=SYMBOL, record_date=str(days[3].date()), ex_date=str(days[4].date()),
                                    record_date_primary_verified_v12=True)])
        result = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: b}, catalog, []).run()
        self.assertEqual(result[0]['first_interruption']['date'], str(days[3].date()))
        suffix = result[1].iloc[3:]
        self.assertTrue(suffix.nav_cny.isna().all())
        self.assertEqual(len(result[1]), len(days))
        self.assertEqual(len(result[4]), len(scores))
        self.assertTrue(result[4].iloc[1:].status.eq('NOT_EXECUTED_ACCOUNT_STATE_UNRESOLVED').all())
        self.assertIsNone(result[0]['whole_history_win_rate'])

    def test_ambiguous_record_detects_already_sold_possible_entitlement(self):
        days, b, scores, catalog = fixture()
        catalog = pd.DataFrame([dict(symbol=SYMBOL, record_date=None, ex_date=str(days[8].date()))])
        result = PhysicalReplay(days, scores.iloc[:1], 'asr', 5, {SYMBOL: b}, catalog, []).run()
        self.assertEqual(result[0]['first_interruption']['reason'], 'RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT')
        self.assertEqual(result[3].iloc[0].state, 'UNRESOLVED_ACTION_EXPOSURE')
        self.assertIsNone(result[3].iloc[0].net_pnl_cny)

    def test_future_evidence_cannot_filter_earlier_buys(self):
        days, b, scores, catalog = fixture()
        baseline = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: b}, catalog, []).run()
        catalog = pd.DataFrame([dict(symbol=SYMBOL, record_date=str(days[8].date()), ex_date=str(days[9].date()),
                                    record_date_primary_verified_v12=True)])
        changed = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: b}, catalog, []).run()
        cutoff = str(days[7].date())
        pd.testing.assert_frame_equal(baseline[2].query('date <= @cutoff'), changed[2].query('date <= @cutoff'))

    def test_future_price_perturbation_leaves_earlier_execution_equal(self):
        days, b, scores, catalog = fixture()
        base = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: b}, catalog, []).run()
        altered = b.copy()
        altered.loc[days[10:], ['raw_open', 'raw_close', 'open', 'close', 'amount']] *= 1.5
        variant = PhysicalReplay(days, scores, 'asr', 5, {SYMBOL: altered}, catalog, []).run()
        cutoff = str(days[9].date())
        pd.testing.assert_frame_equal(base[2].query('date <= @cutoff'), variant[2].query('date <= @cutoff'))
        pd.testing.assert_frame_equal(base[1].query('date <= @cutoff'), variant[1].query('date <= @cutoff'))

    def test_top20_ties_and_no_reanchoring(self):
        days, _, _, _ = fixture()
        scores = pd.DataFrame([dict(date=day, symbol=f'sh{600000+i}', asr=1.) for day in days for i in range(25)])
        picks = rank_signals(scores, 'asr', days)
        self.assertEqual(len(picks), len(days[::5])*20)
        self.assertEqual(picks.iloc[0].symbol, 'sh600000')
        self.assertEqual(picks.iloc[19].symbol, 'sh600019')
        self.assertEqual(sorted(picks.date.unique()), list(days[::5]))


if __name__ == '__main__':
    unittest.main(verbosity=2)
