"""Forward timing and same-pool/data-source invariants, without network calls."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import sha
from asr_forward_akshare_v80 import feature_matrix, load_cache, source_rows, target_window


class ForwardAKShareTests(unittest.TestCase):
    def test_horizons_use_next_open_and_h_plus_one_observed_session(self):
        sessions = pd.bdate_range('2026-11-17',periods=7).strftime('%Y-%m-%d').tolist()
        for horizon, exit_date in [(1,'2026-11-19'),(3,'2026-11-23'),(5,'2026-11-25')]:
            with self.subTest(horizon=horizon):
                window = target_window('2026-11-17',sessions,horizon)
                self.assertEqual(window['entry_date'],'2026-11-18')
                self.assertEqual(window['exit_date'],exit_date)
                self.assertEqual(window['status'],'QUOTE_WINDOW_OBSERVED')

    def test_unknown_future_sessions_do_not_get_fabricated_dates(self):
        window = target_window('2026-11-17',['2026-11-16','2026-11-17'],5)
        self.assertIsNone(window['entry_date']); self.assertIsNone(window['exit_date'])
        self.assertEqual(window['future_sessions_observed'],0)
        window = target_window('2026-11-17',['2026-11-17','2026-11-18'],1)
        self.assertEqual(window['entry_date'],'2026-11-18'); self.assertIsNone(window['exit_date'])

    def test_unordered_duplicate_missing_signal_or_unregistered_horizon_rejected(self):
        for sessions,horizon in [(['2026-11-18','2026-11-17'],1),(['2026-11-17']*2,1),(['2026-11-18'],1),(['2026-11-17'],2)]:
            with self.subTest(sessions=sessions,horizon=horizon), self.assertRaises(ValueError):
                target_window('2026-11-17',sessions,horizon)

    def test_same_date_cache_avoids_all_client_calls(self):
        identities = [dict(symbol=s,name='示例') for s in ['sh600000','sz000001']]
        cache = {r['symbol']:dict(bars='fixture',bars_sha256='hash',provider_name='示例') for r in identities}
        factory = Mock(side_effect=AssertionError('No source request permitted'))
        rows, complete = source_rows({},identities,Path('unused'),cache,factory)
        self.assertTrue(complete); self.assertEqual(len(rows),2); factory.assert_not_called()

    def test_fresh_collection_reuses_one_client_for_batch_circuit(self):
        identities = [dict(symbol=s,name='示例') for s in ['sh600000','sz000001']]
        client = Mock(); client.fetch.side_effect=lambda symbol,*_:dict(symbol=symbol,ok=True)
        factory = Mock(return_value=client)
        rows, complete = source_rows(dict(history_start='2025-01-01',day='2026-11-17'),identities,Path('unused'),None,factory)
        factory.assert_called_once(); self.assertEqual(client.fetch.call_count,2)
        self.assertTrue(complete); self.assertTrue(all(r['source_mode']=='ASRDataClient' for r in rows))

    def test_consecutive_failures_stop_without_partial_signal(self):
        identities = [dict(symbol=str(i),name='示例') for i in range(10)]
        client = Mock(); client.fetch.side_effect=lambda symbol,*_:dict(symbol=symbol,ok=False)
        rows, complete = source_rows(dict(history_start='2025-01-01',day='2026-11-17'),identities,Path('unused'),None,Mock(return_value=client))
        self.assertFalse(complete); self.assertEqual(len(rows),3)
        self.assertEqual(client.fetch.call_count,3)

    def test_old_canonical_snapshot_cannot_replace_current_data(self):
        with patch('asr_forward_akshare_v80.read',return_value=dict(end='2026-11-16',report_directory='unused')):
            with self.assertRaisesRegex(ValueError,'prior-date cache'):
                load_cache(dict(day='2026-11-17',canonical_cache=dict(protocol='old')),['sh600000'])

    def test_provider_risk_name_excludes_stock_on_same_input_matrix(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'bars.parquet'; n=270
            close=np.linspace(10,20,n)
            bars=pd.DataFrame(dict(date=pd.bdate_range(end='2026-11-17',periods=n).strftime('%Y-%m-%d'),
                                   open=close*.999,close=close,high=close*1.01,low=close*.99,
                                   volume=np.arange(n)+10000,amount=np.full(n,100000000.)))
            bars.to_parquet(path,index=False)
            records=[dict(symbol='sh600000',bars=str(path),bars_sha256=sha(path),provider_name='普通公司'),
                     dict(symbol='sz000001',bars=str(path),bars_sha256=sha(path),provider_name='*ST示例')]
            identities=[dict(symbol=r['symbol'],name='普通公司') for r in records]
            panel, exclusions=feature_matrix(records,identities,'2026-11-17')
            self.assertEqual(panel.symbol.tolist(),['sh600000'])
            self.assertEqual(exclusions,[dict(symbol='sz000001',reason='RISK_OR_EXIT_NAME')])
            self.assertEqual(len(panel.select_dtypes(include=['float32']).columns),66)


if __name__ == '__main__':
    unittest.main()
