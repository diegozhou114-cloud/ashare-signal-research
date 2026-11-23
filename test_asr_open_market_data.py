from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from asr_eastmoney_pairs_v78 import sha
import asr_market_data_v145 as earlier
import asr_open_market_data as market


DAY = '2026-11-20'
START = '2025-01-01'


class BaoStockFallbackTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_normalize_quotes_and_remove_halted_placeholders(self):
        shape = ['date', 'open', 'close', 'high', 'low', 'volume', 'amount', 'tradestatus', 'isST']
        frame = pd.DataFrame([['2026-11-19', '1.0', '1.0', '1.0', '1.0', '0', '0', '0', '1'],
                              [DAY, '10.0', '10.1', '10.2', '9.7', '200', '2001', '1', '0']],
                             columns=shape)
        bars = market.normalize(frame, START, DAY)
        self.assertEqual(bars.date.tolist(), [DAY])
        self.assertEqual(bars.volume.tolist(), [2.0])
        self.assertEqual(bars.amount.tolist(), [2001])
        with self.assertRaisesRegex(ValueError, 'units'):
            market.normalize(frame.assign(amount='200100'), START, DAY)

    def test_terminal_soft_failure_immediately_dispatches_live_or_replayed_fallback(self):
        table = self.root / 'bars.parquet'
        pd.DataFrame({'date': [DAY]}).to_parquet(table)
        calls = []

        def timed_out(directory, provider, symbol, start, end):
            calls.append((provider, symbol))
            return dict(provider=provider, symbol=symbol, ok=False, category='UNAVAILABLE',
                        error_type='HARD_DEADLINE', child_reaped=True)

        def backup(directory, symbol, start, end):
            calls.append((market.BAOSTOCK, symbol))
            return dict(provider=market.BAOSTOCK, symbol=symbol, ok=True, bars=str(table), bars_sha256=sha(table))

        router = market.DataRouter(self.root / 'vendor', minimum_rows=1)
        with (patch.object(earlier, 'run_provider', side_effect=timed_out),
              patch.object(market, 'collect', side_effect=backup)):
            selected, route = router.fetch('sh600000', START, DAY)
            router.fetch('sz000001', START, DAY)
        self.assertEqual([p for p, _ in calls], [*earlier.PROVIDERS, market.BAOSTOCK, market.BAOSTOCK])
        self.assertEqual(selected['provider'], market.BAOSTOCK)
        self.assertLess(route['fourth_source']['fallback_dispatch_gap_seconds'], 1)

    def test_valid_primary_skips_baostock_and_stale_baostock_stays_unresolved(self):
        selected = dict(provider='akshare_eastmoney', symbol='sh600000', ok=True)
        with (patch.object(earlier.DataRouter, 'fetch', return_value=(selected, {'ok': True})),
              patch.object(market, 'collect') as source):
            router = market.DataRouter(self.root, minimum_rows=1)
            self.assertEqual(router.fetch('sh600000', START, DAY)[0], selected)
            source.assert_not_called()
        (self.root / 'sh600000').mkdir()
        table = self.root / 'stale.parquet'
        pd.DataFrame({'date': ['2026-11-19']}).to_parquet(table)
        backup = dict(provider=market.BAOSTOCK, symbol='sh600000', ok=True, bars=str(table), bars_sha256=sha(table))
        with (patch.object(earlier.DataRouter, 'fetch', return_value=(None, {'required_sessions': [DAY]})),
              patch.object(market, 'collect', return_value=backup)):
            bars, report = router.fetch('sh600000', START, DAY)
        self.assertIsNone(bars)
        self.assertFalse(report['ok'])
        self.assertEqual(report['fourth_source']['coverage']['missing_required_sessions'], [DAY])
