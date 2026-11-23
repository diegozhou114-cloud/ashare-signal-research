"""New source-adapter boundary tests; no old research suites or network calls."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from asr_eastmoney_pairs_v78 import AccessRestricted, Collector, fixed_sample, parameters, run, validate_pair


def body(symbol='sh600000', adjustment=0):
    prices = ('10,11,12,9' if adjustment == 0 else '20,22,24,18')
    return dict(rc=0, data=dict(code=symbol[2:], market=1 if symbol.startswith('sh') else 0,
                name='示例公司', klines=[f'2026-11-16,{prices},10000,10500000,0,0,0,0',
                                         f'2026-11-17,{prices},10000,10500000,0,0,0,0']))


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


class SourceBoundaryTests(unittest.TestCase):
    def pair(self, raw=None, hfq=None):
        return validate_pair(encode(body() if raw is None else raw),
                             encode(body(adjustment=2) if hfq is None else hfq),
                             'sh600000', '2025-01-01', '2026-11-17')

    def test_real_amount_and_unadjusted_prices_survive(self):
        bars, facts = self.pair()
        self.assertEqual(bars.close.tolist(), [22., 22.])
        self.assertEqual(bars.raw_close.tolist(), [11., 11.])
        self.assertEqual(bars.amount.tolist(), [10500000., 10500000.])
        self.assertEqual(bars.volume.tolist(), [10000., 10000.])
        self.assertTrue(facts['has_end_date'])
        self.assertFalse(facts['historical_pit_complete'])

    def test_reject_wrong_identity_market_missing_and_empty_data(self):
        cases = []
        for key, value in [('code', '000001'), ('market', 0), ('name', ''), ('klines', [])]:
            raw = body(); raw['data'][key] = value; cases.append(raw)
        cases.extend([dict(rc=1, data=None), dict(rc=0, data=None)])
        for raw in cases:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.pair(raw=raw)

    def test_reject_wrong_dates_volume_amount_and_nonfinite(self):
        for field, replacement in [(0, '2026-11-18'), (5, '10001'),
                                    (6, '10500001'), (1, 'NaN'), (2, 'inf'), (3, '-1')]:
            hfq = body(adjustment=2)
            parts = hfq['data']['klines'][-1].split(','); parts[field] = replacement
            hfq['data']['klines'][-1] = ','.join(parts)
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.pair(hfq=hfq)

    def test_reject_duplicates_unordered_out_of_range_and_weekends(self):
        raw = body()
        cases = [list(reversed(raw['data']['klines'])),
                 [raw['data']['klines'][0]] * 2,
                 [raw['data']['klines'][0].replace('2026-11-16', '2026-11-15')],
                 [raw['data']['klines'][0].replace('2026-11-16', '2024-12-31')]]
        for lines in cases:
            r = copy.deepcopy(raw); h = body(adjustment=2)
            r['data']['klines'] = lines
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                self.pair(raw=r, hfq=h)

    def test_stale_tail_is_retained_and_never_inferred_suspended(self):
        r, h = body(), body(adjustment=2)
        r['data']['klines'].pop(); h['data']['klines'].pop()
        bars, facts = self.pair(raw=r, hfq=h)
        self.assertEqual(len(bars), 1)
        self.assertFalse(facts['has_end_date'])
        self.assertNotIn('is_suspended', bars)

    def test_volume_unit_and_price_envelope_guard(self):
        r, h = body(), body(adjustment=2)
        for value in (105000., 0., -1.):
            for item in (r, h):
                parts = item['data']['klines'][0].split(','); parts[6] = str(value)
                item['data']['klines'][0] = ','.join(parts)
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.pair(raw=r, hfq=h)

    def test_raw_hfq_mismatch_and_ohlc_inversion(self):
        h = body(adjustment=2); h['data']['klines'].pop()
        with self.assertRaises(ValueError):
            self.pair(hfq=h)
        r = body(); r['data']['klines'][0] = r['data']['klines'][0].replace('10,11,12,9', '10,11,8,9')
        with self.assertRaises(ValueError):
            self.pair(raw=r)

    def test_only_main_board_raw_and_hfq_queries(self):
        self.assertEqual(parameters('sz000001', 2, '2025-01-01', '2026-11-17')['secid'], '0.000001')
        for symbol, adjustment in [('sz300001', 0), ('sh688001', 2), ('sh600000', 1)]:
            with self.assertRaises(ValueError):
                parameters(symbol, adjustment, '2025-01-01', '2026-11-17')

    def test_http_no_retry_no_redirect_preserves_failure_and_budget(self):
        with tempfile.TemporaryDirectory() as temp:
            session = Mock()
            session.get.side_effect = requests.Timeout('injected timeout')
            collector = Collector(temp, 1, 0, session)
            with self.assertRaises(requests.Timeout):
                collector.fetch('sh600000', 0, '2025-01-01', '2026-11-17')
            receipt = json.loads(next(Path(temp).rglob('receipt.json')).read_text())
            self.assertEqual(receipt['error_type'], 'Timeout')
            self.assertEqual(receipt['retries'], 0)
            with self.assertRaisesRegex(ValueError, 'budget'):
                collector.fetch('sh600000', 2, '2025-01-01', '2026-11-17')
            self.assertEqual(session.get.call_count, 1)
            self.assertFalse(session.get.call_args.kwargs['allow_redirects'])

    def test_verification_redirect_and_rate_limit_stop_with_raw_evidence(self):
        for status, content in [(200, b'<!doctype html><html>verify</html>'), (302, b''), (429, b'limited')]:
            with self.subTest(status=status), tempfile.TemporaryDirectory() as temp:
                session = Mock()
                session.get.return_value = Mock(status_code=status, content=content)
                collector = Collector(temp, 2, 0, session)
                with self.assertRaises(AccessRestricted):
                    collector.fetch('sh600000', 0, '2025-01-01', '2026-11-17')
                self.assertEqual(next(Path(temp).rglob('response.bin')).read_bytes(), content)
                self.assertFalse(json.loads(next(Path(temp).rglob('receipt.json')).read_text())['ok'])
                self.assertEqual(session.get.call_count, 1)

    def test_frozen_sample_is_order_invariant_and_balanced(self):
        universe = json.loads((Path(__file__).parent / 'reports_v3/asr_v53/tencent_forward/2026-11-13/universe.json').read_text())
        selected = fixed_sample(universe)
        self.assertEqual(selected, fixed_sample(list(reversed(universe))))
        self.assertEqual(len(selected), 64)
        self.assertEqual(len({r['symbol'] for r in selected}), 64)
        self.assertEqual([r['symbol'] for r in selected[:4]], ['sh600000', 'sz000001', 'sh603486', 'sz002385'])
        for prefix in ('sh600', 'sh601', 'sh603', 'sh605', 'sz000', 'sz001', 'sz002', 'sz003'):
            self.assertEqual(sum(r['symbol'].startswith(prefix) for r in selected), 8)
        self.assertTrue(all(r['reason'] is None for r in selected))

    def test_run_stops_on_three_failures_access_block_or_failed_pilots(self):
        universe_file = Path(__file__).parent / 'reports_v3/asr_v53/tencent_forward/2026-11-13/universe.json'
        universe = json.loads(universe_file.read_text())
        for mode, expected_calls, expected_halt in [('timeout', 3, 'THREE_CONSECUTIVE_FAILURES'),
                                                   ('access', 1, 'ACCESS_RESTRICTION_STOP'),
                                                   ('short_pilots', 8, 'PILOT_GATE_FAILED')]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                write = dict(universe='universe.json', samples=fixed_sample(universe),
                             frozen_sha256={}, start='2025-01-01', end='2026-11-17',
                             registered_at='2026-11-17T00:00:00+00:00',
                             maximum_requests=128, minimum_gap_seconds=.5, consecutive_failure_stop=3,
                             data_directory='data', report_directory='report')
                (root / 'universe.json').write_text(json.dumps(universe))
                (root / 'spec.json').write_text(json.dumps(write))
                session = Mock()
                if mode == 'timeout':
                    session.get.side_effect = requests.Timeout('injected')
                elif mode == 'access':
                    session.get.return_value = Mock(status_code=403, content=b'blocked')
                else:
                    def response(url, *, params, **kwargs):
                        market, code = params['secid'].split('.')
                        symbol = ('sh' if market == '1' else 'sz') + code
                        return Mock(status_code=200, content=encode(body(symbol, int(params['fqt']))))
                    session.get.side_effect = response
                with patch('asr_eastmoney_pairs_v78.ROOT', root), \
                     patch('asr_eastmoney_pairs_v78.current_session'), \
                     patch('asr_eastmoney_pairs_v78.subprocess.check_output', side_effect=['fake\n', (root / 'spec.json').read_bytes()]), \
                     patch('asr_eastmoney_pairs_v78.requests.Session', return_value=session), \
                     patch('asr_eastmoney_pairs_v78.time.sleep'), patch('builtins.print'):
                    summary = run('spec.json')
                self.assertEqual(session.get.call_count, expected_calls)
                self.assertEqual(summary['halted_reason'], expected_halt)
                self.assertFalse(summary['sample_complete'])
                self.assertEqual(summary['diagnostic_scores'], {})
                self.assertEqual(summary['new_full_pool_signal_days'], 0)
                self.assertIsNone(summary['qualified_win_rate'])
                session.close.assert_called_once()


if __name__ == '__main__':
    unittest.main()
