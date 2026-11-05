"""Offline regressions for historical aliases and daily-net tax accounting."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from asr_action_priority import exposures
from asr_historical_universe import build_intervals, members
from asr_primary_fetch import fetch, verified_receipt
from settlement_v7 import DailyNetCashLedger, transfer_fee


def event(**updates):
    value = dict(event_id='fixture', symbol='sh600036', announcement_date='2024-07-01',
        record_date='2024-07-02', ex_date='2024-07-03', pay_date='2024-07-03',
        cash_per_share='1', bonus_per_share='0', transfer_per_share='0',
        primary_verified=True, primary_sha256='a'*64)
    value.update(updates);return value


def book(events=None, days=None, lineages=()):
    return DailyNetCashLedger(200000, days if days is not None else pd.bdate_range('2024-07-01', '2024-07-09'),
        [event()] if events is None else events, lineages)


def through_record(b):
    b.on_open('2024-07-01');b.buy('sh600036', 1000, 10);b.on_close()
    b.on_open('2024-07-02');b.on_close()


def ledger_state(b):
    state = deepcopy(b.__dict__)
    state['calendar'] = state['calendar'].tolist()
    return state


class DailyNetTests(unittest.TestCase):
    def test_same_day_rebuy_preserves_tax_age_without_debit(self):
        b = book();through_record(b);b.on_open('2024-07-03')
        b.sell('sh600036', 600, 10);b.buy('sh600036', 600, 10);b.on_close()
        self.assertEqual(b.claims[0]['locked_tax'], 0)
        self.assertEqual(b.tax_lots[0]['quantity'], 1000)
        self.assertEqual(b.tax_lots[0]['acquired'], pd.Timestamp('2024-07-01'))
        self.assertEqual(len([l for l in b.physical_lots if l['quantity']]), 2)
        self.assertFalse(any(r['kind'] == 'tax_debit' for r in b.receipts))

    def test_partial_net_sell_taxes_net_only(self):
        b = book();through_record(b);b.on_open('2024-07-03')
        b.sell('sh600036', 600, 10);b.buy('sh600036', 400, 10);b.on_close()
        self.assertEqual(b.claims[0]['remaining_qty'], 800)
        self.assertEqual(b.claims[0]['locked_tax'], Decimal('40.00'))
        self.assertEqual(b.tax_reserve(), Decimal('200.00'))

    def test_net_acquisition_adds_only_new_net_lot(self):
        b = book();through_record(b);b.on_open('2024-07-03')
        b.sell('sh600036', 400, 10);b.buy('sh600036', 700, 10);b.on_close()
        self.assertEqual([l['quantity'] for l in b.tax_lots], [1000, 300])
        self.assertEqual(b.tax_lots[1]['acquired'], pd.Timestamp('2024-07-03'))
        self.assertEqual(b.claims[0]['remaining_qty'], 1000)

    def test_fifo_net_disposal_across_lots_and_entitlements(self):
        b = book();b.on_open('2024-07-01');b.buy('sh600036', 500, 10);b.on_close()
        b.on_open('2024-07-02');b.buy('sh600036', 500, 10);b.on_close()
        b.on_open('2024-07-03');b.sell('sh600036', 800, 10);b.buy('sh600036', 200, 10);b.on_close()
        self.assertEqual([l['quantity'] for l in b.tax_lots], [0, 400])
        self.assertEqual([c['locked_tax'] for c in b.claims], [Decimal('100'), Decimal('20')])

    def test_t_plus_one_uses_physical_not_tax_lots(self):
        b = book();through_record(b);b.on_open('2024-07-03')
        b.sell('sh600036', 1000, 10);b.buy('sh600036', 1000, 10)
        state = ledger_state(b)
        with self.assertRaisesRegex(ValueError, r'T\+1'): b.sell('sh600036', 100, 10)
        self.assertEqual(ledger_state(b), state)
        b.on_close();self.assertEqual(b.tax_lots[0]['quantity'], 1000)

    def test_cash_credit_only_at_pay_close(self):
        b = book();through_record(b);b.on_open('2024-07-03')
        self.assertEqual(b.cash, Decimal('190000'))
        b.on_close();self.assertEqual(b.cash, Decimal('191000'))
        self.assertEqual(b.available_cash(), Decimal('190800'))

    def test_claim_uses_record_close_after_net_trades(self):
        b = book();b.on_open('2024-07-01');b.buy('sh600036', 1000, 10);b.on_close()
        b.on_open('2024-07-02');b.sell('sh600036', 500, 10);b.buy('sh600036', 200, 10);b.on_close()
        self.assertEqual(b.claims[0]['original_qty'], 700)

    def test_buy_on_ex_date_not_entitled(self):
        b = book();b.on_open('2024-07-01');b.on_close();b.on_open('2024-07-02');b.on_close()
        b.on_open('2024-07-03');b.buy('sh600036', 100, 10);b.on_close()
        self.assertEqual(b.claims, [])

    def test_explicit_tax_receipt_and_duplicate_is_atomic(self):
        b = book();through_record(b);b.on_open('2024-07-03');b.sell('sh600036', 1000, 10);b.on_close()
        b.on_open('2024-07-04');b.debit_tax(100, 'actual-receipt')
        state = ledger_state(b)
        with self.assertRaises(ValueError): b.debit_tax(100, 'actual-receipt')
        self.assertEqual(ledger_state(b), state)
        b.on_close();snap = b.snapshot({})
        self.assertEqual(snap['cash'], '200900.00')
        self.assertEqual(snap['dividend_tax_reserve'], '100.00')
        self.assertEqual(snap['nav_cny'], '200800.00')

    def test_long_period_close_fails_without_partial_tax_commit(self):
        b = book(days=pd.bdate_range('2024-07-01', '2024-08-02'));through_record(b)
        for day in b.calendar[(b.calendar > '2024-07-02') & (b.calendar < '2024-08-01')]:
            b.on_open(day);b.on_close()
        self.assertTrue(b.snapshot({'sh600036':10})['tax_reserve_is_upper_bound'])
        b.on_open('2024-08-01');b.sell('sh600036', 1000, 10)
        state = ledger_state(b)
        with self.assertRaisesRegex(ValueError, 'beyond'): b.on_close()
        self.assertEqual(ledger_state(b), state)

    def test_unknown_bonus_old_tax_or_unverified_events_reject(self):
        for update in [dict(primary_verified=False), dict(bonus_per_share='1'),
            dict(transfer_per_share='1'), dict(record_date='2015-01-01', ex_date='2015-01-02',
            pay_date='2015-01-02', announcement_date='2014-12-25')]:
            with self.subTest(update=update), self.assertRaises(ValueError): book([event(**update)])

    def test_earlier_missing_entitlement_history_rejects(self):
        with self.assertRaisesRegex(ValueError, 'Earlier entitlement'): book(days=pd.bdate_range('2024-07-03', '2024-07-05'))

    def test_no_skipped_session_or_unsettled_snapshot(self):
        b = book();b.on_open('2024-07-01')
        with self.assertRaises(ValueError): b.snapshot({})
        b.on_close()
        with self.assertRaises(ValueError): b.on_open('2024-07-03')

    def test_primary_code_change_keeps_both_lot_ages(self):
        lineage = dict(old_symbol='sz000022', new_symbol='sz001872', effective_date='2024-07-03',
            announcement_date='2024-07-03', primary_verified=True, quantity_unchanged=True,
            tax_holding_period_continues=True)
        b = book([event(symbol='sz000022')], lineages=[lineage])
        b.on_open('2024-07-01');b.buy('sz000022', 1000, 10);b.on_close()
        b.on_open('2024-07-02')
        with self.assertRaises(ValueError): b.buy('sz001872', 100, 10)
        b.on_close();b.on_open('2024-07-03')
        with self.assertRaises(ValueError): b.buy('sz000022', 100, 10)
        b.sell('sz001872', 100, 10);b.on_close()
        self.assertEqual(b.tax_lots[0]['acquired'], pd.Timestamp('2024-07-01'))
        self.assertEqual(b.tax_lots[0]['symbol'], 'sz001872')
        self.assertEqual(b.claims[0]['locked_tax'], Decimal('20'))


class UniverseTests(unittest.TestCase):
    def inputs(self):
        master = pd.DataFrame([dict(symbol='sz000022', listing_date='', delisting_date='',
            snapshot_status='unknown'), dict(symbol='sz001872', listing_date='1993-05-05', delisting_date='', snapshot_status='listed')])
        basic = pd.DataFrame([dict(symbol='sz000022', type='1', ipoDate='1993-05-05', outDate='2018-12-26'),
            dict(symbol='sz001872', type='1', ipoDate='1993-05-05', outDate='')])
        lineage = [dict(old_symbol='sz000022', new_symbol='sz001872', effective_date='2018-12-26',
            lineage_id='sz000022', primary_verified=True, quantity_unchanged=True)]
        return master, basic, lineage

    def test_alias_boundary_no_future_new_code_or_duplicate(self):
        intervals = build_intervals(*self.inputs())
        self.assertEqual(members(intervals, '2018-12-25').symbol.tolist(), ['sz000022'])
        self.assertEqual(members(intervals, '2018-12-26').symbol.tolist(), ['sz001872'])
        self.assertFalse(intervals.strict_pit_eligible.any())

    def test_conflicting_delisting_dates_keep_outer_candidate_only(self):
        m,b,_ = self.inputs();m.loc[0,'delisting_date'] = '2018-12-27'
        pool = build_intervals(m,b,[])
        self.assertIn('delisting_date_disagreement', pool.iloc[0].interval_issues)
        self.assertIn('sz000022', members(pool, '2018-12-26').symbol.values)
        self.assertFalse(pool.tradable_qualified.any())

    def test_duplicate_source_identity_rejects(self):
        m,b,l = self.inputs()
        with self.assertRaises(ValueError): build_intervals(pd.concat([m,m]),b,l)

    def test_unverified_alias_rejects(self):
        m,b,l = self.inputs();l[0]['primary_verified'] = False
        with self.assertRaises(ValueError): build_intervals(m,b,l)

    def test_daily_overlap_detection_rejects(self):
        pool = build_intervals(*self.inputs());pool.loc[1,'candidate_from'] = '1993-05-05'
        with self.assertRaisesRegex(ValueError, 'Double'): members(pool, '2013-01-04')

    def test_no_pnl_selection_and_ex_date_entry_excluded(self):
        gaps = pd.DataFrame([dict(symbol='sh600036',factor_observed_date='2024-07-03')])
        batches = pd.DataFrame([dict(symbol='sh600036', entry_date='2024-07-03',exit_date='2024-07-04',batch_id=1),
            dict(symbol='sh600036',entry_date='2024-07-02',exit_date='2024-07-03',batch_id=2)])
        self.assertEqual(exposures(gaps,batches,'asr').batch_id.tolist(), [2])


class FeeAndReceiptTests(unittest.TestCase):
    def test_transfer_rate_effective_dates_both_markets(self):
        for symbol in ['sh600036','sz000001']:
            self.assertEqual(transfer_fee('2015-08-01',symbol,100000), Decimal('2'))
            self.assertEqual(transfer_fee('2022-04-28',symbol,100000), Decimal('2'))
            self.assertEqual(transfer_fee('2022-04-29',symbol,100000), Decimal('1'))
        with self.assertRaises(ValueError): transfer_fee('2015-07-31','sh600036',100000)
        with self.assertRaises(ValueError): transfer_fee('2027-01-01','sh600036',100000)

    def test_failed_primary_attempt_preserved_after_success(self):
        import requests
        class Response:
            content=b'%PDF-fixture';status_code=200;url='https://example.org/test'
        with TemporaryDirectory() as temporary, patch('asr_primary_fetch.ROOT',Path(temporary)):
            with patch('asr_primary_fetch.requests.get',side_effect=[requests.Timeout('fixture'),Response()]):
                path=fetch('fixture','https://example.org/test')
            manifest=json.loads((path.parent/'manifest.json').read_text())
            self.assertEqual([x['ok'] for x in manifest],[False,True])
            self.assertIn('error',manifest[0])
            self.assertEqual(verified_receipt('https://example.org/test',manifest[1]['sha256']),path)
            path.write_bytes(b'mutated')
            with self.assertRaisesRegex(ValueError,'mutated'): fetch('fixture','https://example.org/test')


if __name__ == '__main__': unittest.main()
