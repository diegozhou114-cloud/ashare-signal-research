"""Exercise the new eight-request reservation and mixed live/cache observation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

import asr_quote_observation_v164 as observation


class ObservationSourceTests(unittest.TestCase):
    def test_live_and_same_day_cache_share_the_original_denominator(self):
        day = '2026-11-19'
        symbols = ['sh600000','sh600004','sh600006']
        cache = {symbols[0]:dict(symbol=symbols[0],ok=True)}
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            bars=root/'fresh.parquet'
            pd.DataFrame({'date':[day]}).to_parquet(bars)
            visited=[]
            def fetch(symbol,start,end):
                visited.append((symbol,start,end))
                for i in range(8):
                    req=root/'live'/'vendor'/symbol/'fixture'/'http'/str(i)/'request.json'
                    req.parent.mkdir(parents=True)
                    req.write_text('{}')
                return dict(symbol=symbol,ok=True,bars=str(bars),bars_sha256=observation.sha(bars))
            with patch.object(observation,'ASRDataClient') as client:
                client.return_value.fetch.side_effect=fetch
                records,count=observation.collect_originals(symbols,cache,root,day,8)
            client.assert_called_once_with(root/'live',required_sessions=[day],minimum_rows=1)
            self.assertEqual(visited,[(symbols[1],'2025-01-01',day)])
            self.assertEqual(count,8)
            self.assertEqual([r['symbol'] for r in records],symbols)
            self.assertEqual(records[0]['source_mode'],'SAME_DATE_CAPTURE_CACHE')
            self.assertEqual(records[1]['source_mode'],'ASRDataClient')
            self.assertEqual(records[2]['reason'],'NO_RESERVED_REQUEST_BUDGET')

    def test_stale_live_success_is_rejected_and_all_failure_budget_remains_bounded(self):
        day = '2026-11-19'
        symbols = ['sh600000','sh600004','sh600006','sh600007']
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            bars=root/'stale.parquet'
            pd.DataFrame({'date':['2026-11-18']}).to_parquet(bars)
            with patch.object(observation,'ASRDataClient') as client:
                client.return_value.fetch.return_value = dict(symbol=symbols[0],ok=True,bars=str(bars),bars_sha256=observation.sha(bars))
                with self.assertRaisesRegex(ValueError,'exact latest-day coverage'):
                    observation.collect_originals(symbols,{},root,day,32)
            with patch.object(observation,'ASRDataClient') as client:
                client.return_value.fetch.side_effect = lambda symbol,*args:dict(symbol=symbol,ok=False,reason='ALL_RAW_PROVIDERS_FAILED')
                records,count=observation.collect_originals(symbols,{},root,day,32)
            self.assertEqual(client.return_value.fetch.call_count,3)
            self.assertEqual(count,0)
            self.assertEqual(records[-1]['reason'],'NOT_ATTEMPTED_AFTER_THREE_FAILURES')


if __name__=='__main__':
    unittest.main()
