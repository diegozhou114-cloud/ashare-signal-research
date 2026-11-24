import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import asr_session_market_data as market
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_market_data_v145 import TENCENT
from research import observe_required_sessions as observation


class RequiredSessionDataTests(unittest.TestCase):
    def test_stale_batch_and_resume_table_dispatch_to_source_with_both_legs(self):
        symbol, entry, exit_day = 'sh600000', '2026-11-19', '2026-11-24'
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            stale = root / 'exit_only.parquet'
            full = root / 'both_legs.parquet'
            close = {'raw_open': 10.0, 'raw_close': 10.1, 'raw_high': 10.2,
                     'raw_low': 9.9, 'volume': 20.0, 'amount': 20100.0}
            pd.DataFrame([dict(date=exit_day, **close)]).to_parquet(stale)
            pd.DataFrame([dict(date=entry, **close), dict(date=exit_day, **close)]).to_parquet(full)
            batch_row = dict(provider=market.PROVIDER, symbol=symbol, ok=True,
                             bars=str(stale), bars_sha256=sha(stale), rows=1)
            capture = root / 'previous'
            folder = capture / 'canonical' / symbol
            folder.mkdir(parents=True)
            write_json(folder / 'result.json', dict(batch_row, start=entry, end=exit_day))

            def raw(directory, provider, stock, start, end):
                if provider != TENCENT:
                    return dict(provider=provider, symbol=stock, ok=False, category='UNAVAILABLE',
                                error_type='HARD_DEADLINE', child_reaped=True)
                return dict(provider=provider, symbol=stock, ok=True, bars=str(full),
                            bars_sha256=sha(full), rows=2)

            factors = root / 'factors.parquet'
            pd.DataFrame({'date': ['1900-01-01'], 'factor': [1.0]}).to_parquet(factors)
            factor_receipt = dict(ok=True, factors=str(factors), source_response_sha256='test')

            def batch(directory, *args):
                directory.mkdir(parents=True)
                return {'available': True, 'selected': {symbol: batch_row}}

            with (
                patch.object(market, 'fetch_group', side_effect=batch),
                patch('asr_market_data_v145.run_provider', side_effect=raw),
                patch('asr_market_data.collect_one', return_value=factor_receipt),
            ):
                result, = market.collect([symbol], entry, exit_day, root / 'new',
                                         required_sessions=[entry], previous=capture)
            self.assertTrue(result['ok'], result)
            self.assertEqual(result['raw_provider'], TENCENT)
            self.assertEqual(pd.read_parquet(result['bars']).date.tolist(), [entry, exit_day])
            coverage = json.loads((root / 'new/tickflow/sh600000_coverage.json').read_text())
            self.assertEqual(coverage['missing_required_sessions'], [entry])
            route = json.loads((root / 'new/vendor/sh600000/route.json').read_text())
            self.assertEqual(route['required_sessions'], [entry, exit_day])
            self.assertEqual(route['attempts'][0]['worker']['error_type'], 'HARD_DEADLINE')
            self.assertLess(route['attempts'][1]['fallback_dispatch_gap_seconds'], 1)
            with patch.object(market, 'fetch_group') as fetch:
                resumed, = market.collect([symbol], entry, exit_day, root / 'resumed',
                                          required_sessions=[entry], previous=root / 'new')
                fetch.assert_not_called()
            self.assertEqual(resumed, result)

    def test_observation_requires_entry_from_the_audited_trading_calendar(self):
        protocol, profile, context = 'protocol.json', 'ranking.json', 'context.json'
        dates = ['2026-11-19', '2026-11-20', '2026-11-23', '2026-11-24', '2026-11-25']
        specs = {
            protocol: dict(archived_profiles=[profile], market_contexts=[context]),
            profile: dict(status='SEALED_FOUR_MODEL_BATCH_RANKINGS', day=dates[0]),
        }

        def observe(*args):
            observation.archived.collect(['sh600000'], dates[0], dates[-1], 'output', minimum_rows=1)

        with (
            patch.object(observation, 'committed'),
            patch.object(observation, 'read', side_effect=specs.__getitem__),
            patch.object(observation, 'current_context', return_value=(None, pd.DataFrame({'date': dates}), None)),
            patch.object(observation.batch, 'observe', side_effect=observe),
            patch.object(observation, 'collect') as fetch,
        ):
            observation.observe(protocol)
            fetch.assert_called_once_with(['sh600000'], dates[0], dates[-1], 'output',
                                          required_sessions=[dates[1]], factor_profile=None, minimum_rows=1)
