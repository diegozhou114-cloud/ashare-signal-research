"""Real worker deadlines and offline SDK replay through the current ASR client.

The hung workers are injected faults. Sina bytes are the previously captured
v133 responses, not new market observations or live availability evidence.
"""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

import asr_akshare_router_live as sdk
from asr_eastmoney_pairs_v78 import ROOT, sha
from asr_market_data_v111 import ASRDataClient


CAPTURE = ROOT / 'reports_v3/asr_v133/live_sources_20261119/summary.json'


class WorkerFailoverIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.children = []
        self.addCleanup(self.reap_children)

    def reap_children(self):
        for child in self.children:
            if child.poll() is None:
                child.kill()
            child.wait(timeout=2)

    def fixture(self, symbol):
        capture = json.loads(CAPTURE.read_text())
        row = next(r for r in capture['results'] if r['result']['symbol'] == symbol)
        selected = next(a['worker'] for a in row['route']['attempts'] if a.get('accepted'))
        replay = []
        for request in sorted(Path(selected['bars']).parent.glob('http/*/request.json')):
            receipt = json.loads(request.with_name('receipt.json').read_text())
            response = request.with_name('response.bin')
            self.assertEqual(sha(response), receipt['response_sha256'])
            replay.append(dict(request=str(request), response=str(response),
                               sha256=receipt['response_sha256'], http_status=receipt['http_status']))
        self.assertEqual(len(replay), 5)
        self.assertEqual(sha(row['result']['bars']), row['result']['bars_sha256'])
        return replay, pd.read_parquet(row['result']['bars'])

    def test_hung_primary_reaped_then_real_backup_sdk_and_next_stock_skip(self):
        fixtures = {symbol: self.fixture(symbol) for symbol in ('sh600000', 'sz000001')}
        original_popen = subprocess.Popen
        dispatches = []

        def spawn(command, **kwargs):
            request = json.loads(Path(command[-1]).read_text())
            if request['provider'] == 'akshare_eastmoney':
                command = [sys.executable, '-c', 'import time; time.sleep(30)']
            elif self.children:
                self.assertIsNotNone(self.children[0].returncode, 'Primary must be reaped before fallback')
            child = original_popen(command, **kwargs)
            self.children.append(child)
            dispatches.append((request['provider'], request['symbol']))
            return child

        def provider(directory, name, symbol, start, end):
            replay = fixtures[symbol][0] if name == 'akshare_sina' else None
            return sdk.run_provider(directory, name, symbol, start, end, replay_http=replay)

        client = ASRDataClient(self.directory / 'client')
        with (patch('asr_market_data_v111.run_provider', side_effect=provider),
              patch.object(sdk.subprocess, 'Popen', side_effect=spawn),
              patch.dict(sdk.base.DEADLINES, akshare_eastmoney=.05),
              patch('asr_market_data.collect_one', side_effect=AssertionError('Unexpected factor HTTP'))):
            for symbol in fixtures:
                result = client.fetch(symbol, '2025-01-01', '2026-11-18')
                self.assertTrue(result['ok'], result)
                self.assertEqual(result['raw_provider'], 'akshare_sina')
                self.assertEqual(result['factor_origin'], 'SAME_SINA_RESPONSE_SET')
                pd.testing.assert_frame_equal(pd.read_parquet(result['bars']), fixtures[symbol][1], check_exact=True)

        self.assertEqual(dispatches, [('akshare_eastmoney', 'sh600000'),
                                      ('akshare_sina', 'sh600000'), ('akshare_sina', 'sz000001')])
        vendor = self.directory / 'client/vendor'
        first = json.loads((vendor / 'sh600000/route.json').read_text())
        failure = first['attempts'][0]['worker']
        self.assertEqual(failure['error_type'], 'HARD_DEADLINE')
        self.assertTrue(failure['child_reaped'])
        self.assertGreaterEqual(first['attempts'][1]['fallback_dispatch_gap_seconds'], 0)
        self.assertLess(first['attempts'][1]['fallback_dispatch_gap_seconds'], 1)
        second = json.loads((vendor / 'sz000001/route.json').read_text())
        self.assertTrue(second['attempts'][0]['skipped'])
        self.assertEqual(client.router.unavailable, {'akshare_eastmoney': 'HARD_DEADLINE'})
        self.assertEqual(len(list(vendor.glob('*/akshare_sina/http/*/request.json'))), 10)
        self.assertTrue(all(child.returncode is not None for child in self.children))

    def test_both_hung_workers_reaped_without_publishing_bars(self):
        original_popen = subprocess.Popen

        def spawn(command, **kwargs):
            if self.children:
                self.assertIsNotNone(self.children[-1].returncode)
            child = original_popen([sys.executable, '-c', 'import time; time.sleep(30)'], **kwargs)
            self.children.append(child)
            return child

        client = ASRDataClient(self.directory / 'client')
        with (patch.object(sdk.subprocess, 'Popen', side_effect=spawn),
              patch.dict(sdk.base.DEADLINES, akshare_eastmoney=.05, akshare_sina=.05),
              patch('asr_market_data.collect_one', side_effect=AssertionError('Unexpected factor HTTP'))):
            result = client.fetch('sh600000', '2025-01-01', '2026-11-18')

        self.assertFalse(result['ok'])
        self.assertEqual(result['reason'], 'ALL_RAW_PROVIDERS_FAILED')
        self.assertNotIn('bars', result)
        self.assertFalse(list(self.directory.rglob('bars.parquet')))
        self.assertEqual(len(self.children), 2)
        self.assertTrue(all(child.returncode is not None for child in self.children))
        route = json.loads((self.directory / 'client/vendor/sh600000/route.json').read_text())
        self.assertFalse(route['ok'])
        self.assertFalse(route['absence_proves_suspension'])
        self.assertTrue(all(a['worker']['child_reaped'] for a in route['attempts']))


if __name__ == '__main__':
    unittest.main(verbosity=2)
