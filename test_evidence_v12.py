"""Evidence boundaries and physical exchange accounting, entirely offline."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

import pandas as pd

import asr_collect_evidence_v12 as collect
from asr_evidence_v12 import supplement_catalog, recompute_exposures, apply_reviewed_dates
from share_exchange_v12 import exchange_bounds, ExchangeFixtureLedger
from settlement_bridge_v9 import require_model_qualification


def old_event():
    return dict(symbol='sh600270', ex_date='2018-06-20', record_date=None,
        primary_event_verified=False, record_date_conflict=False, issues='record_date_unknown')


def candidates(dates, ex='2018-06-20'):
    return pd.DataFrame([dict(symbol='sh600270', ex_date=ex, record_date=d, receipt_sha256='a'*64) for d in dates],
                        columns=['symbol', 'ex_date', 'record_date', 'receipt_sha256'])


def fixture_event():
    return dict(old_symbol='sh600270', new_symbol='sh601598', exchange_ratio='3.8225', primary_verified=True,
        last_trading_date='2018-12-12', record_date='2018-12-27', first_listing_date='2019-01-18',
        primary_refs=[dict(sha256='b'*64)])


class RecordDateEvidence(unittest.TestCase):
    def test_unique_candidate_is_not_primary(self):
        row = supplement_catalog(pd.DataFrame([old_event()]), candidates(['2018-06-19'])).iloc[0]
        self.assertEqual(row.record_date, '2018-06-19')
        self.assertFalse(row.primary_event_verified)

    def test_conflict_stays_unknown(self):
        row = supplement_catalog(pd.DataFrame([old_event()]), candidates(['2018-06-18', '2018-06-19'])).iloc[0]
        self.assertIsNone(row.record_date)
        self.assertTrue(row.record_date_conflict)

    def test_existing_conflict_cannot_be_silently_cleared(self):
        old = dict(old_event(), record_date_conflict=True)
        self.assertIsNone(supplement_catalog(pd.DataFrame([old]), candidates(['2018-06-19'])).iloc[0].record_date)

    def test_same_day_registration_is_rejected(self):
        row = supplement_catalog(pd.DataFrame([old_event()]), candidates(['2018-06-20'])).iloc[0]
        self.assertTrue(row.record_date_conflict)
        self.assertIsNone(row.record_date)

    def test_other_ex_date_does_not_fill_target(self):
        result = supplement_catalog(pd.DataFrame([old_event()]), candidates(['2018-06-18'], '2018-06-19'))
        self.assertIsNone(result.loc[result.ex_date.eq('2018-06-20'), 'record_date'].iloc[0])

    def test_primary_date_is_not_full_action_verification(self):
        event = dict(symbol='sh600270', ex_date='2018-06-20', record_date='2018-06-19',
                     announcement_date='2018-06-15', announcement_id='123')
        result = apply_reviewed_dates(pd.DataFrame([old_event()]), [event])
        self.assertTrue(result.iloc[0].record_date_primary_verified_v12)
        self.assertFalse(result.iloc[0].primary_event_verified)

    def test_primary_date_requires_exact_issuer_key(self):
        event = dict(symbol='sh601598', ex_date='2018-06-20', record_date='2018-06-19',
                     announcement_date='2018-06-15', announcement_id='123')
        with self.assertRaisesRegex(ValueError, 'exactly one'):
            apply_reviewed_dates(pd.DataFrame([old_event()]), [event])

    def test_recompute_all_batches_at_record_close(self):
        catalog = pd.DataFrame([dict(old_event(), record_date='2018-06-19')])
        batches = pd.DataFrame([
            dict(symbol='sh600270', batch_id=1, entry_date='2018-06-19', exit_date='2018-06-20'),
            dict(symbol='sh600270', batch_id=2, entry_date='2018-06-18', exit_date='2018-06-19'),
            dict(symbol='sh600270', batch_id=3, entry_date='2018-06-20', exit_date=None)])
        exposed, unique = recompute_exposures(catalog, {'asr': batches, 'ridge': batches}, '2018-06-20')
        self.assertEqual(set(exposed.batch_id), {1})
        self.assertEqual(set(exposed.account), {'asr', 'ridge'})
        self.assertEqual(len(unique), 1)


class ExchangeAccounting(unittest.TestCase):
    def ledger(self, quantity=400):
        calendar = pd.DatetimeIndex(pd.to_datetime(['2018-12-12', '2018-12-13', '2019-01-17', '2019-01-18']))
        ledger = ExchangeFixtureLedger(200000, calendar, fixture_event())
        ledger.on_open(calendar[0])
        ledger.buy('sh600270', quantity, 20, 5)
        ledger.on_close()
        return ledger, calendar

    def test_exact_400_becomes_1529(self):
        self.assertEqual(exchange_bounds(400, '3.8225')['lower_quantity'], 1529)
        self.assertTrue(exchange_bounds(400, '3.8225')['uniquely_determined'])

    def test_fractional_share_is_a_bound_not_allocation(self):
        value = exchange_bounds(100, '3.8225')
        self.assertEqual((value['lower_quantity'], value['upper_quantity']), (382, 383))
        self.assertFalse(value['actual_custody_allocation_verified'])
        self.assertIsNone(value['automatic_cash_option_cny'])

    def test_nonphysical_quantity_rejected(self):
        for q in [0, -100, '100.1']:
            with self.subTest(q=q), self.assertRaises(ValueError):
                exchange_bounds(q, '3.8225')

    def test_unverified_exchange_rejected(self):
        e = dict(fixture_event(), primary_verified=False)
        with self.assertRaises(ValueError):
            ExchangeFixtureLedger(200000, pd.to_datetime(['2019-01-18']), e)

    def test_invalid_exchange_clock_rejected(self):
        e = dict(fixture_event(), first_listing_date='2018-12-12')
        with self.assertRaises(ValueError):
            ExchangeFixtureLedger(200000, pd.to_datetime(['2018-12-12']), e)

    def test_suspension_and_prelisting_both_block_trades(self):
        ledger, calendar = self.ledger()
        ledger.on_open(calendar[1])
        with self.assertRaisesRegex(ValueError, 'suspension'):
            ledger.sell('sh600270', 400, 20)
        with self.assertRaisesRegex(ValueError, 'not yet listed'):
            ledger.buy('sh601598', 100, 5)

    def test_conversion_preserves_cash_and_acquisition_and_reconciles_sale(self):
        ledger, calendar = self.ledger()
        original_cash = ledger.cash
        for day in calendar[1:-1]:
            ledger.on_open(day)
            ledger.on_close()
        ledger.on_open(calendar[-1])
        self.assertEqual(ledger.cash, original_cash)
        self.assertEqual(ledger.physical_lots[0]['acquired'], calendar[0])
        self.assertEqual(ledger.tax_lots[0]['quantity'], 1529)
        ledger.sell('sh601598', 1529, 5, 6)
        ledger.on_close()
        final = ledger.snapshot({})
        self.assertEqual(final['cash'], '199634.00')
        self.assertEqual(final['physical_shares'], {'sh601598': 0})
        self.assertEqual(final['tax_shares'], {'sh601598': 0})

    def test_fractional_conversion_does_not_change_cash_or_shares(self):
        ledger, calendar = self.ledger(100)
        for day in calendar[1:-1]:
            ledger.on_open(day)
            ledger.on_close()
        before = deepcopy((ledger.cash, ledger.physical_lots, ledger.tax_lots))
        with self.assertRaisesRegex(ValueError, 'Fractional allocation'):
            ledger.on_open(calendar[-1])
        self.assertEqual((ledger.cash, ledger.physical_lots, ledger.tax_lots), before)

    def test_partial_evidence_cannot_qualify_model(self):
        with self.assertRaisesRegex(ValueError, 'Full physical model replay blocked'):
            require_model_qualification(dict(complete_event_coverage=False))


class ReceiptEvidence(unittest.TestCase):
    def test_neeq_complete_pagination(self):
        with tempfile.TemporaryDirectory() as d:
            paths = []
            for page, count in [(0, 20), (1, 1)]:
                content = [dict(companyCd='400245', publishDate='2024-11-01',
                    destFilePath=f'/{page}_{i}.pdf') for i in range(count)]
                value = dict(number=page, size=20, numberOfElements=count, totalElements=21,
                             lastPage=page == 1, content=content)
                p = Path(d)/f'{page}.json'
                p.write_text('asr('+json.dumps([dict(listInfo=value)])+')')
                paths.append((p, dict(sha256=str(page)*64)))
            with patch.object(collect, 'request_receipt', side_effect=paths) as http:
                rows = collect.neeQ_announcements('400245', '2024-01-01', '2024-12-31')
            self.assertEqual(len(rows), 21)
            self.assertEqual(http.call_count, 2)
            self.assertEqual({r['receipt_sha256'] for r in rows}, {'0'*64, '1'*64})

    def test_neeq_incomplete_or_wrong_page_is_rejected(self):
        for number, total, message in [(0, 2, 'Incomplete'), (1, 1, 'misnumbered')]:
            with self.subTest(number=number, total=total), tempfile.TemporaryDirectory() as d:
                p = Path(d)/'page.json'
                value = dict(number=number, size=20, numberOfElements=1, totalElements=total,
                    lastPage=True, content=[dict(companyCd='400245', publishDate='2024-11-01', destFilePath='/a.pdf')])
                p.write_text('asr('+json.dumps([dict(listInfo=value)])+')')
                with patch.object(collect, 'request_receipt', return_value=(p, dict(sha256='a'*64))), \
                        self.assertRaisesRegex(ValueError, message):
                    collect.neeQ_announcements('400245', '2024-01-01', '2024-12-31')

    def test_neeq_wrong_issuer_or_clock_is_rejected(self):
        for code, date in [('400999', '2024-11-01'), ('400245', '2025-01-01')]:
            with self.subTest(code=code, date=date), tempfile.TemporaryDirectory() as d:
                p = Path(d)/'page.json'
                value = dict(number=0, size=20, numberOfElements=1, totalElements=1, lastPage=True,
                    content=[dict(companyCd=code, publishDate=date, destFilePath='/a.pdf')])
                p.write_text('asr('+json.dumps([dict(listInfo=value)])+')')
                with patch.object(collect, 'request_receipt', return_value=(p, dict(sha256='a'*64))), \
                        self.assertRaisesRegex(ValueError, 'Wrong NEEQ issuer or publication clock'):
                    collect.neeQ_announcements('400245', '2024-01-01', '2024-12-31')

    def test_failure_and_cache_and_tampering(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            spec = base/'spec.json'
            spec.write_text(json.dumps(dict(collection=dict(attempts=2, maximum_requests=3, timeout_seconds=1))))
            failed = Mock(status_code=503, content=b'unavailable', url='https://example.invalid/query')
            success = Mock(status_code=200, content=b'{"records":[]}', url='https://example.invalid/query')
            with patch.object(collect, 'DATA', base), patch.object(collect, 'SPEC', spec), \
                    patch.object(collect.requests, 'request', side_effect=[failed, success]) as http:
                path, receipt = collect.request_receipt('test', 'POST', success.url, params={'scode': '600270'})
                self.assertEqual(http.call_count, 2)
                manifest = json.loads((base/'http/manifest.json').read_text())
                self.assertEqual([r['ok'] for r in manifest], [False, True])
                self.assertEqual(collect.request_receipt('again', 'POST', success.url, params={'scode': '600270'})[0], path)
                self.assertEqual(http.call_count, 2)
                path.write_bytes(b'tampered')
                with self.assertRaisesRegex(ValueError, 'Changed receipt'):
                    collect.request_receipt('again', 'POST', success.url, params={'scode': '600270'})


if __name__ == '__main__':
    unittest.main()
