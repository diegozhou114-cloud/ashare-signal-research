"""Observed Sina format regression and the compatible routing path."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from asr_akshare_router_live import DataRouter, factor_payload, history_payload, worker
from asr_eastmoney_pairs_v78 import ROOT, sha


class CompatibleRouterTests(unittest.TestCase):
    def test_actual_k2_history_identity_and_comment_trailer(self):
        path = ROOT / 'data_research/asr_v79/akshare_router_20261117/akshare_sina/sh600000/akshare_sina/http/01/response.bin'
        text = path.read_text()
        self.assertTrue(history_payload(text, 'sh600000').startswith('K2/'))
        for symbol, value in [('sz000001', text), ('sh600000', text + '\nevil()')]:
            with self.subTest(symbol=symbol), self.assertRaises(ValueError):
                history_payload(value, symbol)

    def test_three_actual_factor_responses_are_safe_and_complete(self):
        for symbol in ('sh600000', 'sz000001', 'sh603486'):
            body = (ROOT / 'data_research/asr_v79/akshare_router_20261117/akshare_sina' / symbol / 'akshare_sina/http/05/response.bin').read_text()
            variable, parsed = factor_payload(body, symbol)
            self.assertIn(symbol, variable)
            original = json.JSONDecoder().raw_decode(body, body.index('=') + 1)[0]
            self.assertEqual(len(original['data']), len(parsed['data']))
            self.assertEqual(parsed['data'][0][0], original['data'][0]['d'])
            self.assertEqual(parsed['data'][0][1], float(original['data'][0]['f']))

    def test_code_after_json_or_comment_is_rejected(self):
        prefix = 'var sh600000hfq={"data":[{"d":"2026-01-01","f":"2"}]}'
        for suffix in [';evil()', '\n/* comment */\nevil()', ';window.location="x"']:
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                factor_payload(prefix + suffix, 'sh600000')
        self.assertEqual(factor_payload(prefix + '\n/* harmless trailer */', 'sh600000')[1]['data'][0][1], 2.)

    def test_duplicate_unknown_and_nonpositive_factors_rejected(self):
        for rows in [[{'d':'2026-01-01', 'f':'2', 'unknown':1}],
                     [{'d':'2026-01-01', 'f':'0'}],
                     [{'d':'2026-01-01', 'f':'2'}, {'d':'2026-01-01', 'f':'3'}]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                factor_payload('var sh600000hfq=' + json.dumps({'data': rows}), 'sh600000')

    def test_compatible_router_uses_backup_and_preserves_circuit(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            bars = path / 'fixture.parquet'; bars.write_bytes(b'validated-worker-result')
            def attempt(directory, provider, *args):
                if provider == 'akshare_eastmoney':
                    return dict(provider=provider, ok=False, category='UNAVAILABLE', error_type='ReadTimeout')
                return dict(provider=provider, ok=True, bars=str(bars), bars_sha256=sha(bars))
            router = DataRouter(path / 'routes')
            with patch('asr_akshare_router_live.run_provider', side_effect=attempt) as run:
                selected, _ = router.fetch('sh600000', '2025-01-01', '2026-11-17')
                self.assertEqual(selected['provider'], 'akshare_sina')
                router.fetch('sz000001', '2025-01-01', '2026-11-17')
            self.assertEqual(run.call_count, 3)
            self.assertEqual(router.unavailable, {'akshare_eastmoney':'ReadTimeout'})

    def test_offline_replay_exhaustion_cannot_reach_network(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            request = path / 'request.json'
            request.write_text(json.dumps(dict(directory=str(path), provider='akshare_sina', symbol='sh600000',
                                               start='2025-01-01', end='2026-11-17', replay_http=[])))
            original = requests.sessions.Session.request
            fake = Mock(side_effect=AssertionError('External network prohibited'))
            with patch('requests.sessions.Session.request', fake):
                worker(request)
                self.assertIs(requests.sessions.Session.request, fake)
            self.assertIs(requests.sessions.Session.request, original)
            fake.assert_not_called()
            result = json.loads((path / 'result.json').read_text())
            self.assertFalse(result['ok'])
            self.assertIn('replay exhausted', result['error'])


if __name__ == '__main__':
    unittest.main()
