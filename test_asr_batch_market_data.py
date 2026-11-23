from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import pandas as pd

import asr_batch_market_data as market
from asr_eastmoney_pairs_v78 import sha, write_json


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
