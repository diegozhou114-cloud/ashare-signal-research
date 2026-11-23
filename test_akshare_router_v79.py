"""Fault injection and source-integrity tests, without public-network traffic."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import pandas as pd
import requests

from asr_akshare_router_v79 import DataRouter, SDKHTTP, bounded_wait, factor_payload, validate_sina
from asr_eastmoney_pairs_v78 import AccessRestricted, sha


def sina_frames():
    rows = [dict(date='2026-11-16', open=10., close=11., high=12., low=9., volume=1000000., amount=10500000.),
            dict(date='2026-11-17', open=10., close=11., high=12., low=9., volume=1000000., amount=10500000.)]
    raw = pd.DataFrame(rows)
    hfq = raw.copy()
    hfq[['open', 'close', 'high', 'low']] *= 2
    return rows, raw, hfq


class RouterTests(unittest.TestCase):
    def test_sina_actual_amount_and_share_unit_conversion(self):
        rows, raw, hfq = sina_frames()
        bars = validate_sina(raw, hfq, rows, [['2025-01-01', 2.]], '2025-01-01', '2026-11-17')
        self.assertEqual(bars.volume.tolist(), [10000., 10000.])
        self.assertEqual(bars.amount.tolist(), [10500000., 10500000.])
        self.assertEqual(bars.close.tolist(), [22., 22.])

    def test_sdk_interpolation_dropped_dates_and_modified_amount_rejected(self):
        rows, raw, hfq = sina_frames()
        for kind in ('added', 'dropped', 'amount'):
            altered = raw.copy()
            if kind == 'added':
                extra = altered.iloc[[-1]].assign(date='2026-11-18')
                altered = pd.concat([altered, extra], ignore_index=True)
            elif kind == 'dropped':
                altered = altered.iloc[:1]
            else:
                altered.loc[0, 'amount'] += 1
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                validate_sina(altered, hfq, rows, [['2025-01-01', 2.]], '2025-01-01', '2026-11-17')

    def test_future_factor_cannot_backfill_past_and_wrong_hfq_rejected(self):
        rows, raw, hfq = sina_frames()
        for factors in [[['2026-11-17', 2.]], [['2025-01-01', 3.]]]:
            with self.subTest(factors=factors), self.assertRaises(ValueError):
                validate_sina(raw, hfq, rows, factors, '2025-01-01', '2026-11-17')

    def test_factor_parser_accepts_literals_and_rejects_executable_text(self):
        variable, data = factor_payload('var sh600000hfq={"data":[["2026-01-01","2"]]};', 'sh600000')
        self.assertEqual(variable, 'sh600000hfq')
        self.assertEqual(data['data'], [['2026-01-01', 2.]])
        cases = ['var sh600000hfq=__import__("os").system("false");',
                 'var sz000001hfq={"data":[["2026-01-01",2]]};',
                 'var sh600000hfq={"data":[["2026-01-01",0]]};',
                 'var sh600000hfq={"data":[["2026-01-01",2],["2026-01-01",3]]};']
        for text in cases:
            with self.subTest(text=text), self.assertRaises((ValueError, SyntaxError)):
                factor_payload(text, 'sh600000')

    def test_hard_deadline_terminates_and_reaps_child(self):
        process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
        start = time.monotonic()
        self.assertFalse(bounded_wait(process, .1))
        self.assertIsNotNone(process.poll())
        self.assertLess(time.monotonic() - start, 2)

    def test_completed_child_does_not_trigger_timeout(self):
        process = subprocess.Popen([sys.executable, '-c', 'pass'])
        self.assertTrue(bounded_wait(process, 2))
        self.assertEqual(process.returncode, 0)

    def test_timeout_falls_back_immediately_and_opens_provider_circuit(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            bars = directory / 'validated.parquet'; bars.write_bytes(b'worker-validated-fixture')
            order = []
            def attempt(path, provider, symbol, start, end):
                order.append((provider, symbol))
                if provider == 'akshare_eastmoney':
                    return dict(provider=provider, symbol=symbol, ok=False, category='UNAVAILABLE', error_type='HARD_DEADLINE')
                return dict(provider=provider, symbol=symbol, ok=True, bars=str(bars), bars_sha256=sha(bars))
            router = DataRouter(directory / 'routes')
            with patch('asr_akshare_router_v79.run_provider', side_effect=attempt):
                selected, receipt = router.fetch('sh600000', '2025-01-01', '2026-11-17')
                self.assertEqual(selected['provider'], 'akshare_sina')
                self.assertTrue(receipt['whole_pair_from_one_provider'])
                router.fetch('sz000001', '2025-01-01', '2026-11-17')
            self.assertEqual(order, [('akshare_eastmoney', 'sh600000'), ('akshare_sina', 'sh600000'), ('akshare_sina', 'sz000001')])

    def test_no_partial_pair_return_when_all_providers_fail(self):
        with tempfile.TemporaryDirectory() as temp:
            router = DataRouter(temp)
            with patch('asr_akshare_router_v79.run_provider', side_effect=lambda p, provider, *args: dict(provider=provider, ok=False, category='INVALID_DATA', error_type='ValueError')):
                selected, receipt = router.fetch('sh600000', '2025-01-01', '2026-11-17')
            self.assertIsNone(selected)
            self.assertFalse(receipt['ok'])
            self.assertEqual(len(receipt['attempts']), 2)

    def test_unknown_tencent_proxy_or_duplicate_sources_not_allowed(self):
        for providers in [('akshare_tencent',), ('akshare_sina', 'akshare_sina'), ()]:
            with self.subTest(providers=providers), self.assertRaises(ValueError):
                DataRouter('/unused', providers)

    def test_sdk_timeout_no_redirect_budget_and_global_patch_restored(self):
        with tempfile.TemporaryDirectory() as temp:
            original = requests.sessions.Session.request
            fake = Mock(side_effect=requests.Timeout('injected'))
            with patch('requests.sessions.Session.request', fake):
                with SDKHTTP(temp, 'akshare_eastmoney', 'sh600000') as guard:
                    with self.assertRaises(requests.Timeout):
                        requests.get('https://push2his.eastmoney.com/api/qt/stock/kline/get')
                    with self.assertRaises(AccessRestricted):
                        requests.get('https://web.ifzq.gtimg.cn/blocked')
                self.assertIs(requests.sessions.Session.request, fake)
            self.assertIs(requests.sessions.Session.request, original)
            self.assertEqual(guard.count, 1)
            self.assertEqual(fake.call_count, 1)
            self.assertEqual(fake.call_args.kwargs['timeout'], (3, 5))
            self.assertFalse(fake.call_args.kwargs['allow_redirects'])
            receipt = json.loads(next(Path(temp).rglob('receipt.json')).read_text())
            self.assertEqual(receipt['error_type'], 'Timeout')


if __name__ == '__main__':
    unittest.main()
