from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pandas as pd

import asr_batch_market_data as market
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_market_data_v145 import TENCENT
from asr_open_market_data import BAOSTOCK
from research import capture_completed_session_batch as completed_session
from research import recover_public_capture_factors as recovery
from research import run_public_close_session as closing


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

    def test_factor_timeout_recovery_reuses_each_verified_raw_provider(self):
        for provider in sorted(recovery.RAW_PROVIDERS):
            with self.subTest(provider=provider):
                self.check_factor_recovery(provider)

    def check_factor_recovery(self, provider):
        symbol = 'sh600000'
        capture = self.root / provider / 'capture'
        output = self.root / provider / 'repair'
        source = (capture / 'tickflow' / '0' if provider == market.PROVIDER
                  else capture / 'vendor' / symbol / provider)
        source.mkdir(parents=True)
        raw = source / (symbol + '.parquet' if provider == market.PROVIDER else 'bars.parquet')
        pd.DataFrame({
            'date': [END], 'raw_open': [10.0], 'raw_high': [11.0], 'raw_low': [9.0],
            'raw_close': [10.5], 'volume': [1000.0], 'amount': [1050000.0],
        }).to_parquet(raw, index=False)
        raw_hash = sha(raw)
        raw_receipt = dict(symbol=symbol, provider=provider, ok=True, bars=str(raw),
                           bars_sha256=raw_hash, rows=1, provider_name=None)
        if provider == market.PROVIDER:
            write_json(source / 'result.json', dict(available=True, selected={symbol: raw_receipt}))
        else:
            write_json(source / 'result.json', raw_receipt)
            route_name = 'raw_fallback.json' if provider == BAOSTOCK else 'route.json'
            write_json(source.parent / route_name, dict(symbol=symbol, selected_provider=provider))
        old_row = dict(symbol=symbol, start=START, end=END, ok=False, raw_provider=provider,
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
            self.assertEqual(repaired['raw_capture_archive'], str(capture))
            self.assertFalse((output / 'vendor').exists())
            self.assertEqual(pd.read_parquet(repaired['bars']).close.tolist(), [21.0])
            factor_call.assert_called_once_with(output / 'factors' / symbol, symbol)
            self.assertEqual(sha(old), old_hash)
            raw.write_bytes(b'changed')
            factor_call.reset_mock()
            with self.assertRaisesRegex(ValueError, 'fingerprint'):
                recovery.repair_row(old_row, capture, self.root / provider / 'conflict')
            factor_call.assert_not_called()

    def test_factor_recovery_respects_provider_access_refusal(self):
        row = dict(ok=False, raw_provider=TENCENT, error='Factor source failed: AccessRestricted')
        self.assertFalse(recovery.recoverable(row))

    def test_closing_retries_transport_failure_but_preserves_access_refusal(self):
        archive = self.root / 'capture'
        symbol = 'sh600000'
        route = archive / 'vendor' / symbol / 'route.json'
        route.parent.mkdir(parents=True)
        spec = self.root / 'capture.json'
        write_json(spec, {'data_directory': str(archive)})
        write_json(archive / 'manifest.json', dict(source_complete=False, completed=967, records=[
            dict(ok=False, symbol=symbol, reason='ALL_RAW_PROVIDERS_FAILED')]))
        write_json(route, {'attempts': [{'worker': {'error_type': 'ReadTimeout'}}]})
        checkpoint = self.root / 'capture_resume'
        with patch.object(closing, 'path', side_effect=Path), patch.object(closing, 'capture', return_value=checkpoint) as capture:
            self.assertEqual(closing.retry_transient_capture(spec, archive), checkpoint)
            capture.assert_called_once_with(spec, previous=str(archive), output=str(checkpoint))
            capture.reset_mock()
            group = archive / 'tickflow' / '0'
            group.mkdir(parents=True)
            write_json(group / 'result.json', {'http_status': 429})
            self.assertEqual(closing.retry_transient_capture(spec, archive), archive)
            capture.assert_not_called()

    def test_completed_session_runner_automatically_repairs_saved_raw_data(self):
        symbol = 'sh600000'
        spec = dict(day=END, start=START, stocks=1, symbols=[symbol], minimum_rows=1,
                    frozen_sha256={}, data_directory=self.root / 'capture')
        row = dict(symbol=symbol, ok=False, raw_provider=market.PROVIDER,
                   error='Factor source failed: ReadTimeout')
        with (
            patch.object(completed_session, 'committed'),
            patch.object(completed_session, 'read', return_value=spec),
            patch.object(completed_session, 'path', side_effect=Path),
            patch.object(completed_session, 'current_session'),
            patch.object(completed_session, 'current_context', return_value=([row], None, None)),
            patch.object(completed_session, 'collect', return_value=[row]),
            patch.object(completed_session, 'recover') as repair,
            patch.object(completed_session, 'assemble') as combine,
        ):
            result = completed_session.run('plan')
        archive = self.root / 'capture'
        checkpoint = self.root / 'capture_factors'
        self.assertEqual(result, self.root / 'capture_combined')
        repair.assert_called_once_with('plan', archive, checkpoint, ())
        combine.assert_called_once_with('plan', archive, result, (checkpoint,))
