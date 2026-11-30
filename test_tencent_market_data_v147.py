"""Exercise third-source coverage and real recorded Tencent history boundaries."""
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import asr_akshare_router_live as sdk
from asr_eastmoney_pairs_v78 import ROOT
import asr_market_data_v145 as market
from asr_quote_observation_v164 import MAXIMUM_PER_SYMBOL, collect_originals
import asr_signal_audit_v146 as audit


class ThirdSourceTests(unittest.TestCase):
    def fixture(self, root, session):
        path = root/'source.parquet'
        pd.DataFrame({'date':[session]}).to_parquet(path)
        return path

    def test_timeout_handoff_then_stale_middle_source_uses_sina(self):
        day, start, symbol = '2026-11-19', '2025-01-01', 'sh600000'
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            older = self.fixture(root, '2026-11-18')
            fresh = root/'fresh.parquet'
            pd.DataFrame({'date':[day]}).to_parquet(fresh)
            calls = []

            def worker(directory, provider, identity, start_date, end_date):
                calls.append((provider,identity,start_date,end_date))
                if provider == market.PROVIDERS[0]:
                    return dict(provider=provider,symbol=identity,ok=False,category='UNAVAILABLE',
                                error_type='HARD_DEADLINE',child_reaped=True)
                bars = older if provider == market.TENCENT else fresh
                return dict(provider=provider,symbol=identity,ok=True,bars=str(bars),bars_sha256=market.sha(bars))

            router = market.DataRouter(root/'live', minimum_rows=1)
            with patch.object(market,'run_provider',side_effect=worker):
                result, route = router.fetch(symbol,start,day)
                router.fetch('sh600004',start,day)
            self.assertEqual([c[0] for c in calls], [*market.PROVIDERS,market.TENCENT,'akshare_sina'])
            self.assertEqual(result['provider'],'akshare_sina')
            self.assertEqual(route['attempts'][1]['coverage']['missing_required_sessions'],[day])
            self.assertTrue(route['attempts'][0]['worker']['child_reaped'])
            self.assertEqual(route['unavailable_for_remainder_of_run'],{'akshare_eastmoney':'HARD_DEADLINE'})

    def test_isolated_tencent_read_timeout_falls_back_and_reopens_on_next_stock(self):
        day, start = '2026-11-30', '2025-01-01'
        symbols = ('sh600000', 'sh600004', 'sh600006')
        for recover in (True, False):
            with self.subTest(recover=recover), TemporaryDirectory() as tmp:
                root = Path(tmp)
                fresh = self.fixture(root, day)
                calls = []

                def worker(directory, provider, symbol, start_date, end_date):
                    calls.append((symbol, provider))
                    if provider == market.PROVIDERS[0]:
                        return dict(provider=provider, ok=False, category='UNAVAILABLE', error_type='ConnectionError')
                    if provider == market.TENCENT and (symbol == symbols[1] or symbol == symbols[2] and not recover):
                        return dict(provider=provider, ok=False, category='UNAVAILABLE', error_type='ReadTimeout')
                    return dict(provider=provider, symbol=symbol, ok=True, bars=str(fresh), bars_sha256=market.sha(fresh))

                router = market.DataRouter(root/'live', minimum_rows=1)
                with patch.object(market, 'run_provider', side_effect=worker):
                    _, first = router.fetch(symbols[0], start, day)
                    _, failed = router.fetch(symbols[1], start, day)
                    _, following = router.fetch(symbols[2], start, day)
                self.assertEqual(first['selected_provider'], market.TENCENT)
                self.assertEqual(failed['selected_provider'], 'akshare_sina')
                self.assertEqual([a['provider'] for a in failed['attempts'][-2:]],
                                 [market.TENCENT, 'akshare_sina'])
                self.assertNotIn(market.TENCENT, failed['unavailable_for_remainder_of_run'])
                self.assertIn((symbols[2], market.TENCENT), calls)
                self.assertEqual(following['selected_provider'], market.TENCENT if recover else 'akshare_sina')
                self.assertEqual(market.TENCENT in following['unavailable_for_remainder_of_run'], not recover)

    def test_saved_wire_raw_turnover_both_exchanges_and_independent_parser(self):
        for symbol in ('sh600000','sz000001'):
            file = Path(f'data_research/asr_v144/tencent_raw_20261119/{symbol}.bin')
            with self.subTest(symbol=symbol):
                bars = market.tencent_bars(file.read_bytes(),symbol,'2025-01-01','2026-11-19')
                self.assertEqual((len(bars),bars.date.iloc[0],bars.date.iloc[-1]),(455,'2025-01-02','2026-11-19'))
                reconstructed,_ = audit.raw_pair([dict(file=file,receipt={'ok':True})],
                    market.TENCENT,symbol,'2025-01-01','2026-11-19')
                pd.testing.assert_frame_equal(bars,reconstructed,check_exact=True)
                self.assertTrue(bars.amount.iloc[-1] > 0)

    def test_wire_mutations_block_wrong_identity_missing_turnover_future_and_truncation(self):
        symbol = 'sh600000'
        file = Path(f'data_research/asr_v144/tencent_raw_20261119/{symbol}.bin')
        _, _, raw = file.read_text().strip().partition('=')
        source = json.loads(raw.rstrip(';'))
        for mutation in ('identity','no_amount','future','truncated'):
            value = json.loads(json.dumps(source))
            rows = value['data'][symbol]['day']
            if mutation == 'identity':
                value['data']['sh600004'] = value['data'].pop(symbol)
            elif mutation == 'no_amount':
                del rows[-1][8:]
            elif mutation == 'future':
                rows[-1][0] = '2026-11-20'
            else:
                value['data'][symbol]['day'] = [[(pd.Timestamp(r[0])+pd.Timedelta(days=300)).date().isoformat(),*r[1:]] for r in rows]
                value['data'][symbol]['day'][-1][0] = '2026-11-19'
            text = ('kline_day2025=' + json.dumps(value)).encode()
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                market.tencent_bars(text,symbol,'2025-01-01','2026-11-19')

    def test_observation_reaps_both_timed_out_sources_before_sina(self):
        symbols = ['sh600000', 'sz000001']
        day = '2026-11-18'
        capture = ROOT / 'reports_v3/asr_v133/live_sources_20261119/summary.json'
        captured = {row['result']['symbol']: row for row in json.loads(capture.read_bytes())['results']}
        original_popen = subprocess.Popen
        original_wait = market.bounded_wait
        dispatches, children = [], []

        def reap_children():
            for child in children:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=2)

        self.addCleanup(reap_children)

        def spawn(command, **kwargs):
            request = json.loads(Path(command[-1]).read_bytes())
            provider = request['provider']
            if children:
                self.assertIsNotNone(children[-1].returncode, 'Reap the previous worker before handoff')
            if provider != 'akshare_sina':
                command = [sys.executable, '-c', 'import time; time.sleep(30)']
            child = original_popen(command, **kwargs)
            dispatches.append((provider, request['symbol']))
            children.append(child)
            return child

        def run_sdk(directory, provider, symbol, start, end):
            if provider != 'akshare_sina':
                return sdk.run_provider(directory, provider, symbol, start, end)
            selected = next(attempt['worker'] for attempt in captured[symbol]['route']['attempts']
                            if attempt.get('accepted'))
            replay = []
            for request in sorted(Path(selected['bars']).parent.glob('http/*/request.json')):
                receipt = json.loads(request.with_name('receipt.json').read_bytes())
                replay.append(dict(request=str(request), response=str(request.with_name('response.bin')),
                                   sha256=receipt['response_sha256'], http_status=receipt['http_status']))
            self.assertEqual(len(replay), 5)
            return sdk.run_provider(directory, provider, symbol, start, end, replay_http=replay)

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (patch.object(market, 'run_previous_provider', side_effect=run_sdk),
                  patch.object(subprocess, 'Popen', side_effect=spawn),
                  patch.dict(sdk.base.DEADLINES, akshare_eastmoney=.05),
                  patch.object(market, 'bounded_wait', side_effect=lambda p, _: original_wait(p, .05)),
                  patch('asr_market_data.collect_one', side_effect=AssertionError('Unexpected factor request'))):
                rows, calls = collect_originals(symbols, {}, root, day, MAXIMUM_PER_SYMBOL * len(symbols))
            self.assertEqual(dispatches, [(provider, symbols[0]) for provider in market.PROVIDERS]
                             + [('akshare_sina', symbols[1])])
            self.assertTrue(all(child.returncode is not None for child in children))
            self.assertEqual(calls, 10)
            for row in rows:
                self.assertTrue(row['ok'], row)
                self.assertEqual(row['raw_provider'], 'akshare_sina')
                self.assertEqual(row['factor_origin'], 'SAME_SINA_RESPONSE_SET')
                reference = captured[row['symbol']]['result']
                self.assertEqual(market.sha(reference['bars']), reference['bars_sha256'])
                pd.testing.assert_frame_equal(pd.read_parquet(row['bars']), pd.read_parquet(reference['bars']),
                                              check_exact=True)
            first, second = [json.loads((root/'live/vendor'/symbol/'route.json').read_bytes()) for symbol in symbols]
            for failed, backup in zip(first['attempts'][:2], first['attempts'][1:]):
                receipt = failed['worker']
                self.assertEqual(receipt['error_type'], 'HARD_DEADLINE')
                self.assertTrue(receipt['child_reaped'])
                self.assertLess(backup['fallback_dispatch_gap_seconds'], 1)
            self.assertTrue(all(attempt['skipped'] for attempt in second['attempts'][:2]))


if __name__ == '__main__':
    unittest.main()
