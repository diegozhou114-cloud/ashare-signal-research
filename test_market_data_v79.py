"""The ASR entry point preserves training prices when sources switch."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from asr_market_data import ASRDataClient
from asr_eastmoney_pairs_v78 import sha


class MarketDataTests(unittest.TestCase):
    def fixture(self, path, provider):
        path.mkdir(parents=True)
        bars=pd.DataFrame(dict(date=['2026-11-17'],volume=[10000.],amount=[10500000.],
                               raw_open=[10.],raw_close=[11.],raw_high=[12.],raw_low=[9.],
                               open=[999.],close=[999.],high=[999.],low=[999.]))
        file=path/'bars.parquet';bars.to_parquet(file,index=False)
        return dict(provider=provider,bars=str(file),bars_sha256=sha(file),provider_name='示例公司')

    def test_eastmoney_raw_uses_unrounded_training_factor(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp);selected=self.fixture(path/'vendor_fixture','akshare_eastmoney')
            factor=path/'factors.parquet';pd.DataFrame(dict(date=['1900-01-01'],factor=[2.123456789])).to_parquet(factor,index=False)
            client=ASRDataClient(path/'capture')
            with patch.object(client.router,'fetch',return_value=(selected,dict(selected_provider='akshare_eastmoney'))), \
                 patch('asr_market_data.collect_one',return_value=dict(ok=True,factors=str(factor),source_response_sha256='fixture')):
                result=client.fetch('sh600000','2025-01-01','2026-11-17')
            self.assertTrue(result['ok'])
            bars=pd.read_parquet(result['bars'])
            self.assertEqual(bars.close.iloc[0],11*2.123456789)
            self.assertEqual(bars.amount.iloc[0],10500000.)

    def test_backup_reuses_sina_factor_and_never_issues_an_extra_factor_request(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp);selected=self.fixture(path/'vendor_fixture','akshare_sina')
            response=path/'vendor_fixture/http/05';response.mkdir(parents=True)
            (response/'request.json').write_text(json.dumps(dict(url='https://finance.sina.com.cn/realstock/company/sh600000/hfq.js')))
            (response/'response.bin').write_text('var sh600000hfq={"data":[{"d":"1900-01-01","f":"2"}]}\n/* trailing */')
            client=ASRDataClient(path/'capture')
            with patch.object(client.router,'fetch',return_value=(selected,dict(selected_provider='akshare_sina'))), \
                 patch('asr_market_data.collect_one') as extra:
                result=client.fetch('sh600000','2025-01-01','2026-11-17')
            extra.assert_not_called()
            self.assertTrue(result['ok'])
            self.assertEqual(pd.read_parquet(result['bars']).close.iloc[0],22.)
            self.assertEqual(result['factor_origin'],'SAME_SINA_RESPONSE_SET')

    def test_factor_outage_refuses_wrong_vendor_hfq_and_stops_repeated_calls(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp);selected=self.fixture(path/'vendor_fixture','akshare_eastmoney')
            client=ASRDataClient(path/'capture')
            with patch.object(client.router,'fetch',return_value=(selected,dict(selected_provider='akshare_eastmoney'))), \
                 patch('asr_market_data.collect_one',return_value=dict(ok=False,error_type='HARD_DEADLINE')) as factor:
                a=client.fetch('sh600000','2025-01-01','2026-11-17')
                b=client.fetch('sz000001','2025-01-01','2026-11-17')
            self.assertEqual(factor.call_count,1)
            self.assertFalse(a['ok']);self.assertFalse(b['ok'])
            self.assertNotIn('bars',a)
            self.assertEqual(client.router.unavailable['akshare_sina'],'HARD_DEADLINE')

    def test_same_date_cache_checks_source_stock_identity_before_normalization(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp);selected=self.fixture(path/'vendor_fixture','akshare_eastmoney')
            source=path/'wrong_stock.bin';source.write_text('var sz000001hfq={"data":[{"d":"1900-01-01","f":"2"}]}')
            factors=path/'factors.parquet';pd.DataFrame(dict(date=['1900-01-01'],factor=[2.])).to_parquet(factors,index=False)
            client=ASRDataClient(path/'capture');client.factor_date='2026-11-17'
            client.factor_cache={'sh600000':dict(factors=str(factors),factors_sha256=sha(factors),source_response=str(source),source_response_sha256=sha(source))}
            with patch.object(client.router,'fetch',return_value=(selected,dict(selected_provider='akshare_eastmoney'))), \
                 patch('asr_market_data.collect_one') as query:
                result=client.fetch('sh600000','2025-01-01','2026-11-17')
            self.assertFalse(result['ok']);query.assert_not_called()


if __name__=='__main__':
    unittest.main()
