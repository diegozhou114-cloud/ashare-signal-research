"""Behavioral guards for prospective capture; synthetic inputs only."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

import asr_forward_v53 as f


def bars(n=300):
    dates = pd.bdate_range(end='2026-11-13', periods=n).strftime('%Y-%m-%d')
    c = np.exp(np.cumsum(np.random.default_rng(1).normal(0, .01, n)))*10
    return pd.DataFrame({'date': dates, 'open': c, 'close': c, 'high': c*1.02,
                         'low': c*.98, 'volume': np.arange(n)+1000, 'amount': 40000000.})


class ForwardTests(unittest.TestCase):
    def test_no_past_future_intraday_or_naive_capture(self):
        now = datetime(2026, 11, 13, 7, 11, tzinfo=timezone.utc)
        f.current_session('2026-11-13', now)
        for day, stamp in [('2026-11-12', now), ('2026-11-16', now),
                           ('2026-11-13', now.replace(hour=6)), ('2026-11-13', now.replace(tzinfo=None))]:
            with self.assertRaises(ValueError):
                f.current_session(day, stamp)

    def test_clock_tolerance_and_stale_provider(self):
        now = datetime(2026, 11, 13, 7, 11, tzinfo=timezone.utc)
        f.check_quote_clock(dict(sh000300='20261113151101', sz000001='20261113151101'), '2026-11-13', now)
        for value in ['20261112151100', '20261113145959', '20261113151200']:
            with self.assertRaises(ValueError):
                f.check_quote_clock(dict(sh000300=value, sz000001=value), '2026-11-13', now)

    def test_duplicate_day_preserves_original_bytes(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(f, 'ROOT', Path(tmp)):
            data, pub = f.reserve('2026-11-13')
            f.write_json(pub/'capture.json', {'capture_complete': False})
            before = (pub/'capture.json').read_bytes()
            with self.assertRaises(FileExistsError):
                f.reserve('2026-11-13')
            with self.assertRaises(FileExistsError):
                f.write_json(pub/'capture.json', {})
            self.assertEqual((pub/'capture.json').read_bytes(), before)

    def test_boards_and_names(self):
        for code in ['sh600001', 'sh601001', 'sh603001', 'sh605001', 'sz000001', 'sz001001', 'sz002001', 'sz003001']:
            self.assertTrue(f.main_board(code))
        for code in ['sh688001', 'sz300001', 'bj920001', 'sh900001']:
            self.assertFalse(f.main_board(code))
        for name in ['*ST甲', 'ST甲', '甲退', '', np.nan, 'N甲']:
            self.assertIsNotNone(f.name_reason(name))
        self.assertIsNone(f.name_reason('平安银行'))

    def test_causality_eligibility_and_no_synthetic_stale_price(self):
        b = bars()
        values, reason = f.feature_row(b, '2026-11-13')
        self.assertIsNone(reason)
        self.assertEqual(values.shape, (1, 66))
        self.assertTrue(all(dtype == np.dtype('float32') for dtype in values.dtypes))
        self.assertIsNotNone(f.feature_row(b.iloc[:-1], '2026-11-13')[1])
        self.assertIsNotNone(f.feature_row(b.tail(250), '2026-11-13')[1])
        future = pd.concat([b, b.tail(1).assign(date='2026-11-16', close=10000)], ignore_index=True)
        pd.testing.assert_frame_equal(f.make_features(b), f.make_features(future).iloc[:-1])

    def test_raw_volume_and_amount_and_pair_identity(self):
        b = bars().rename(columns={'date': '日期', 'open': '开盘', 'close': '收盘',
            'high': '最高', 'low': '最低', 'volume': '成交量', 'amount': '成交额'})
        hfq = b.copy()
        for col in ['开盘', '收盘', '最高', '最低']:
            hfq[col] *= 2
        result = f.normalize_pair(b, hfq, '2026-11-13')
        np.testing.assert_array_equal(result.volume, b['成交量'])
        np.testing.assert_array_equal(result.amount, b['成交额'])
        np.testing.assert_array_equal(result.close, hfq['收盘'])
        for corrupt in [hfq.iloc[:-1], hfq.assign(成交量=1), hfq.assign(最高=0), hfq.assign(日期='2026-11-16')]:
            with self.assertRaises(ValueError):
                f.normalize_pair(b, corrupt, '2026-11-13')

    def test_models_receive_identical_matrix_and_ties_sort_by_symbol(self):
        class Model:
            def __init__(self): self.seen = None
            def predict(self, matrix):
                self.seen = matrix.copy()
                return np.ones(len(matrix))
        models = {name: {'model': Model(), 'features': ['body']} for name in ['asr', 'ridge']}
        x = pd.DataFrame({'date': ['2026-11-13']*2, 'symbol': ['sz000002', 'sz000001'],
                          'body': [.1, .2], 'turnover20': [40000000.]*2})
        result = f.score_same_input(x, models)
        pd.testing.assert_frame_equal(models['asr']['model'].seen, models['ridge']['model'].seen)
        for ranking in result.values():
            self.assertEqual(ranking.symbol.tolist(), ['sz000001', 'sz000002'])
        models['ridge']['features'] = ['gap']
        with self.assertRaises(ValueError): f.score_same_input(x, models)

    def test_http_error_raw_and_transport_failure_preserved(self):
        import requests
        response = requests.Response(); response.status_code = 503
        response._content = b'provider unavailable'; response.url = 'https://example.com'
        with tempfile.TemporaryDirectory() as tmp, patch.object(f, 'ROOT', Path(tmp)):
            with patch.object(requests.sessions.Session, 'request', return_value=response):
                with f.Receipts(Path(tmp)/'http') as client:
                    with self.assertRaises(requests.HTTPError):
                        client.call('error', lambda: requests.get('https://example.com'))
            self.assertEqual((Path(tmp)/'http/error/http0.bin').read_bytes(), b'provider unavailable')
            self.assertIn('503', (Path(tmp)/'http/error/receipts.json').read_text())
            with patch.object(requests.sessions.Session, 'request', side_effect=requests.Timeout('timeout')):
                with f.Receipts(Path(tmp)/'http') as client:
                    with self.assertRaises(requests.Timeout):
                        client.call('timeout', lambda: requests.get('https://example.com'))
            self.assertIn('Timeout', (Path(tmp)/'http/timeout/receipts.json').read_text())


if __name__ == '__main__': unittest.main()
