"""New routing decisions on immutable real tables and explicitly injected faults."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha
from asr_market_data_v111 import ASRDataClient, DataRouter

LIVE = 'reports_v3/asr_v93/live_akshare_20261118/summary.json'
GAPS = 'reports_v3/asr_v110/historical_gap_pilot_20261118/summary.json'


def healthy():
    records = json.loads((ROOT / LIVE).read_text())['results']
    return (records[0]['route']['attempts'][0], records[2]['route']['attempts'][1])


class CoverageRouterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.primary, self.backup = healthy()

    def changed(self, name, change):
        result = copy.deepcopy(self.primary)
        frame = change(pd.read_parquet(result['bars']))
        target = self.path / (name + '.parquet')
        frame.to_parquet(target, index=False)
        result.update(bars=str(target), bars_sha256=sha(target))
        return result

    def fetch(self, responses, name='capture', **kwargs):
        router = DataRouter(self.path / name, **kwargs)
        with patch('asr_market_data_v111.run_provider', side_effect=responses) as worker:
            result, route = router.fetch('sh600000', '2025-01-01', '2026-11-17')
        return result, route, worker, router

    def test_healthy_primary_does_not_call_backup(self):
        selected, route, worker, _ = self.fetch([self.primary])
        self.assertEqual(selected, self.primary)
        self.assertTrue(route['ok'])
        self.assertEqual(worker.call_count, 1)

    def test_stale_success_switches_whole_table_without_date_splicing(self):
        stale = self.changed('stale', lambda b: b.iloc[:-1])
        selected, route, worker, router = self.fetch([stale, self.backup])
        self.assertEqual(selected, self.backup)
        self.assertEqual(worker.call_count, 2)
        self.assertTrue(route['attempts'][0]['worker']['ok'])
        self.assertFalse(route['attempts'][0]['accepted'])
        self.assertEqual(route['attempts'][0]['coverage']['missing_required_sessions'], ['2026-11-17'])
        self.assertFalse(router.unavailable)
        self.assertLess(route['attempts'][1]['fallback_dispatch_gap_seconds'], 1.)

    def test_real_three_historical_gaps_try_both_sources_and_remain_unknown(self):
        cases = json.loads((ROOT / GAPS).read_text())['cases']
        for case in cases:
            with self.subTest(symbol=case['symbol']):
                router = DataRouter(self.path / case['symbol'], [case['required_session']], 1)
                results = [r['worker'] for r in case['attempts']]
                with patch('asr_market_data_v111.run_provider', side_effect=results) as worker:
                    selected, route = router.fetch(case['symbol'], case['start'], case['end'])
                self.assertIsNone(selected)
                self.assertEqual(worker.call_count, 2)
                self.assertFalse(route['absence_proves_suspension'])
                self.assertTrue(all(a['coverage']['missing_required_sessions'] == [case['required_session']] for a in route['attempts']))
                self.assertFalse(router.unavailable)

    def test_multiple_required_sessions_include_previous_session(self):
        missing_previous = self.changed('previous', lambda b: b.loc[b.date.ne('2026-11-16')])
        selected, route, _, _ = self.fetch([missing_previous, self.backup], required_sessions=['2026-11-16', '2026-11-17'])
        self.assertEqual(selected, self.backup)
        self.assertEqual(route['attempts'][0]['coverage']['missing_required_sessions'], ['2026-11-16'])

    def test_timeout_switches_and_next_identity_skips_failed_source(self):
        for fault in ('ReadTimeout', 'HARD_DEADLINE'):
            router = DataRouter(self.path / fault)
            failure = dict(provider='akshare_eastmoney', symbol='sh600000', ok=False,
                           category='UNAVAILABLE', error_type=fault)
            second = copy.deepcopy(self.backup)
            second['symbol'] = 'sz000001'  # Only a routing fault fixture, not new market evidence.
            with patch('asr_market_data_v111.run_provider', side_effect=[failure, self.backup, second]) as worker:
                _, first = router.fetch('sh600000', '2025-01-01', '2026-11-17')
                _, last = router.fetch('sz000001', '2025-01-01', '2026-11-17')
            self.assertEqual(worker.call_count, 3)
            self.assertEqual(first['selected_provider'], 'akshare_sina')
            self.assertTrue(last['attempts'][0]['skipped'])
            self.assertLess(first['attempts'][1]['fallback_dispatch_gap_seconds'], 1.)

    def test_empty_duplicate_unordered_short_and_out_of_range_tables_fall_back(self):
        changes = [lambda b: b.iloc[:0], lambda b: pd.concat([b, b.iloc[-1:]]),
                   lambda b: b.iloc[::-1], lambda b: b.iloc[-10:],
                   lambda b: b.assign(date=b.date.where(b.index != 0, '2024-12-31'))]
        for i, change in enumerate(changes):
            with self.subTest(case=i):
                broken = self.changed(str(i), change)
                selected, route, _, _ = self.fetch([broken, self.backup], name=str(i))
                self.assertEqual(selected, self.backup)
                self.assertFalse(route['attempts'][0]['accepted'])

    def test_wrong_identity_provider_or_hash_is_rejected(self):
        for key, value in [('symbol', 'sz000001'), ('provider', 'other'), ('bars_sha256', 'bad')]:
            broken = dict(self.primary, **{key: value})
            selected, route, _, _ = self.fetch([broken, self.backup], name=key)
            self.assertEqual(selected, self.backup)
            self.assertIn('validation_error', route['attempts'][0])

    def test_all_sources_fail_no_partial_result(self):
        failure = dict(provider='akshare_eastmoney', symbol='sh600000', ok=False,
                       category='UNAVAILABLE', error_type='ReadTimeout')
        selected, route, _, _ = self.fetch([failure, dict(failure, provider='akshare_sina')])
        self.assertIsNone(selected)
        self.assertFalse(route['ok'])

    def test_stock_specific_missing_date_does_not_open_batch_circuit(self):
        stale = self.changed('stale', lambda b: b.iloc[:-1])
        router = DataRouter(self.path / 'batch')
        results = [dict(r, symbol=symbol) for symbol in ('sh600000', 'sh600001', 'sh600002', 'sh600003') for r in (stale, self.backup)]
        with patch('asr_market_data_v111.run_provider', side_effect=results) as worker:
            for symbol in ('sh600000', 'sh600001', 'sh600002', 'sh600003'):
                router.fetch(symbol, '2025-01-01', '2026-11-17')
        self.assertEqual(worker.call_count, 8)
        self.assertFalse(router.unavailable)

    def test_invalid_request_never_calls_provider(self):
        with patch('asr_market_data_v111.run_provider') as worker:
            for start, end, required, symbol in [
                ('2025-01-01', '2026-11-17', ['2026-11-18'], 'sh600000'),
                ('2026-11-18', '2026-11-17', None, 'sh600000'),
                ('2025-1-1', '2026-11-17', None, 'sh600000'),
                ('2025-01-01', '2026-11-17', None, 'sz300001')]:
                with self.assertRaises(ValueError):
                    DataRouter(self.path / 'invalid', required).fetch(symbol, start, end)
            for required, rows in [([], 251), (None, 0), (None, True)]:
                with self.assertRaises(ValueError):
                    DataRouter(self.path / 'invalid', required, rows)
        worker.assert_not_called()

    def test_existing_output_is_not_overwritten(self):
        _, _, _, router = self.fetch([self.primary])
        with patch('asr_market_data_v111.run_provider') as worker, self.assertRaises(FileExistsError):
            router.fetch('sh600000', '2025-01-01', '2026-11-17')
        worker.assert_not_called()

    def test_client_backup_preserves_exact_training_formula_without_extra_factor_call(self):
        client = ASRDataClient(self.path / 'client')
        stale = self.changed('stale', lambda b: b.iloc[:-1])
        with patch('asr_market_data_v111.run_provider', side_effect=[stale, self.backup]), \
             patch('asr_market_data.collect_one') as factor:
            result = client.fetch('sh600000', '2025-01-01', '2026-11-17')
        factor.assert_not_called()
        self.assertTrue(result['ok'])
        self.assertEqual(result['raw_provider'], 'akshare_sina')
        self.assertEqual(result['factor_origin'], 'SAME_SINA_RESPONSE_SET')
        expected = json.loads((ROOT / LIVE).read_text())['results'][2]['result']
        self.assertEqual(sha(expected['bars']), expected['bars_sha256'])
        pd.testing.assert_frame_equal(pd.read_parquet(result['bars']), pd.read_parquet(expected['bars']), check_exact=True)

    def test_client_missing_dates_never_requests_factors_or_publishes_bars(self):
        stale = self.changed('stale', lambda b: b.iloc[:-1])
        client = ASRDataClient(self.path / 'client')
        with patch('asr_market_data_v111.run_provider', side_effect=[stale, dict(stale, provider='akshare_sina')]), \
             patch('asr_market_data.collect_one') as factor:
            result = client.fetch('sh600000', '2025-01-01', '2026-11-17')
        factor.assert_not_called()
        self.assertFalse(result['ok'])
        self.assertNotIn('bars', result)


if __name__ == '__main__':
    unittest.main()
