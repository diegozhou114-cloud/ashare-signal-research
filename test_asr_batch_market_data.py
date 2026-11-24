from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pandas as pd

import asr_batch_market_data as market
from asr_eastmoney_pairs_v78 import sha, write_json
from research import recover_public_capture_factors as recovery


START, END = '2025-01-01', '2026-11-20'


class BatchMarketDataTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_fresh_batch_row_prevents_individual_request_only_for_matching_stock(self):
        fallback = Mock(unavailable={}, fetch=Mock(return_value=(None, {'ok': False})))
        router = market.BatchRouter(fallback, minimum_rows=1)
        target = self.root / 'bars.parquet'
        pd.DataFrame({'date': [END]}).to_parquet(target)
        router.current = {'sh600000': dict(provider=market.PROVIDER, symbol='sh600000', ok=True,
                                           bars=str(target), bars_sha256=sha(target))}
        self.assertTrue(router.fetch('sh600000', START, END)[1]['ok'])
        fallback.fetch.assert_not_called()
        self.assertFalse(router.fetch('sz000001', START, END)[1]['ok'])
        fallback.fetch.assert_called_once_with('sz000001', START, END)
        fallback.fetch.reset_mock()
        router.fetch('sh600000', START, '2026-11-23')
        fallback.fetch.assert_called_once_with('sh600000', START, '2026-11-23')

    def test_hung_batch_worker_reaped_before_individual_fallback(self):
        real_spawn = subprocess.Popen
        real_wait = market.bounded_wait
        child = []
        completed = []

        def spawn(*_, **options):
            process = real_spawn([sys.executable, '-c', 'import time; time.sleep(20)'], **options)
            child.append(process)
            return process

        fallback = Mock(unavailable={})
        client = Mock(router=fallback)

        def fetch(symbol, start, end):
            self.assertIsNotNone(child[0].poll())
            completed.append(symbol)
            return {'symbol': symbol, 'ok': False}

        client.fetch.side_effect = fetch
        with (patch.object(market.subprocess, 'Popen', side_effect=spawn),
              patch.object(market, 'bounded_wait', side_effect=lambda process, _: real_wait(process, .05)),
              patch.object(market, 'FallbackClient', return_value=client), patch.object(market, 'BATCH_SIZE', 1)):
            market.collect(['sh600000', 'sz000001'], START, END, self.root / 'capture', minimum_rows=1)
        self.assertEqual(len(child), 1)
        self.assertEqual(completed, ['sh600000', 'sz000001'])
        self.assertTrue((self.root / 'capture/tickflow/0/failure.json').exists())

    def test_interrupted_capture_reuses_exact_end_and_retries_only_missing_identity(self):
        previous = self.root / 'previous' / 'canonical'
        first = previous / 'sh600000'
        first.mkdir(parents=True)
        table = first / 'bars.parquet'
        pd.DataFrame({'date': [END]}).to_parquet(table)
        saved = dict(symbol='sh600000', ok=True, start=START, end=END, bars=str(table),
                     bars_sha256=sha(table), rows=1)
        write_json(first / 'result.json', saved)
        second = previous / 'sz000001'
        second.mkdir()
        (second / 'result.json').write_text('{"symbol":')
        new = dict(symbol='sz000001', ok=True)
        client = Mock(router=Mock(unavailable={}), fetch=Mock(return_value=new))
        with (patch.object(market, 'FallbackClient', return_value=client),
              patch.object(market, 'fetch_group', return_value={'available': True, 'selected': {}}) as fetch):
            result = market.collect(['sh600000', 'sz000001'], START, END, self.root / 'new',
                                    minimum_rows=1, previous=previous.parent)
        self.assertEqual(result, [saved, new])
        self.assertEqual(fetch.call_args.args[1], ['sz000001'])
        client.fetch.assert_called_once_with('sz000001', START, END)

        table.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'Changed source table'):
            market.collect(['sh600000'], START, END, self.root / 'tampered',
                           minimum_rows=1, previous=previous.parent)
        self.assertFalse((self.root / 'tampered').exists())

    def test_factor_timeout_recovery_reuses_verified_raw_and_preserves_original_receipt(self):
        symbol = 'sh600000'
        capture = self.root / 'capture'
        output = self.root / 'repair'
        source = capture / 'vendor' / symbol / recovery.PROVIDER
        source.mkdir(parents=True)
        raw = source / 'bars.parquet'
        pd.DataFrame({
            'date': [END], 'raw_open': [10.0], 'raw_high': [11.0], 'raw_low': [9.0],
            'raw_close': [10.5], 'volume': [1000.0], 'amount': [1050000.0],
        }).to_parquet(raw, index=False)
        raw_hash = sha(raw)
        write_json(source / 'result.json', dict(symbol=symbol, provider=recovery.PROVIDER, ok=True,
                  bars=str(raw), bars_sha256=raw_hash, rows=1, provider_name=None))
        write_json(source.parent / 'route.json', dict(symbol=symbol, selected_provider=recovery.PROVIDER))
        old_row = dict(symbol=symbol, start=START, end=END, ok=False, raw_provider=recovery.PROVIDER,
                       error='Factor source unavailable for this run: ReadTimeout')
        old = capture / 'canonical' / symbol / 'result.json'
        old.parent.mkdir(parents=True)
        write_json(old, old_row)
        old_hash = sha(old)
        factors = self.root / 'factors.parquet'
        pd.DataFrame({'date': [END], 'factor': [2.0]}).to_parquet(factors, index=False)
        result = dict(ok=True, factors=str(factors), factors_sha256=sha(factors), source_response_sha256='fixture')
        with (patch('asr_signal_audit_v87.ROOT', self.root),
              patch.object(recovery, 'collect_one', return_value=result) as factor_call):
            repaired, error = recovery.repair_row(old_row, capture, output)
            self.assertIsNone(error)
            self.assertTrue(repaired['ok'])
            self.assertEqual(repaired['raw_source_sha256'], raw_hash)
            self.assertEqual(pd.read_parquet(repaired['bars']).close.tolist(), [21.0])
            factor_call.assert_called_once_with(output / 'factors' / symbol, symbol)
            self.assertEqual(sha(old), old_hash)
            raw.write_bytes(b'changed')
            factor_call.reset_mock()
            with self.assertRaisesRegex(ValueError, 'fingerprint'):
                recovery.repair_row(old_row, capture, self.root / 'conflict')
            factor_call.assert_not_called()
