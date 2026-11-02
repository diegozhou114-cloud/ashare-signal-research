"""离线测试多源数据契约，不请求网络、不写真实排名。"""
import unittest
from unittest.mock import patch
import pandas as pd
from datetime import datetime
from zoneinfo import ZoneInfo
import source_router_v3 as sr
import data_v3
import data_refresh_v31 as refresh
from automation_contract_v31 import business_status
from data_refresh_v31 import coverage_counts
CN=ZoneInfo('Asia/Shanghai')
class Response:
    def __init__(self,j):self.j=j
    def json(self):return self.j

def raw(date='2026-10-30',volume=12300):
    return [{'day':date,'open':10.,'high':11.,'low':9.,'close':10.5,'volume':volume}]
class Tests(unittest.TestCase):
    def test_fallback_on_stale_or_failure(self):
        good=sr.normalize(raw(),'tencent_raw','2026-10-30')
        with patch.dict(sr.PROVIDERS,{'sina':lambda *a:sr.normalize(raw('2026-10-29'),'sina','2026-10-30'),'tencent':lambda *a:good}):
            b,a=sr.fetch_raw('sh600000','2026-10-30',order=['sina','tencent'])
        self.assertEqual(a[-1]['provider'],'tencent');self.assertFalse(a[0]['ok']);self.assertEqual(len(b),1)
    def test_all_stale_refuses(self):
        with patch.dict(sr.PROVIDERS,{'bad':lambda *a:sr.normalize(raw('2026-10-29'),'bad','2026-10-30')}):
            with self.assertRaises(sr.SourceUnavailable):sr.fetch_raw('s','2026-10-30',order=['bad'])
    def test_tencent_units_and_today_excluded(self):
        data={'data':{'sh600000':{'day':[['2026-10-30',10,10.5,11,9,123],['2026-11-02',10,10.5,11,9,999]]}}}
        with patch.object(sr,'request',return_value=Response(data)):b=sr.tencent('sh600000',25,'2026-10-30')
        self.assertEqual(b.volume.iloc[0],12300);self.assertEqual(len(b),1)
        with patch.object(sr,'request',return_value=Response({'data':{'sh600000':{'qfqday':data['data']['sh600000']['day']}}})):
            with self.assertRaises(ValueError):sr.tencent('sh600000',25,'2026-10-30')
    def test_em_raw_units(self):
        data={'data':{'klines':['2026-10-30,10,10.5,11,9,123,125000']}}
        with patch.object(sr,'request',return_value=Response(data)):b=sr.eastmoney('sh600000',25,'2026-10-30')
        self.assertEqual(b.volume.iloc[0],12300);self.assertEqual(b.amount_actual.iloc[0],125000)
    def test_invalid_price_or_volume_refuses(self):
        a=raw();a[0]['low']=12
        with self.assertRaises(ValueError):sr.normalize(a,'x','2026-10-30')
        a=raw();a[0]['volume']=float('inf')
        with self.assertRaises(ValueError):sr.normalize(a,'x','2026-10-30')
    def test_overlap_guard(self):
        b=sr.normalize(raw(),'x','2026-10-30');old=pd.DataFrame({'date':[pd.Timestamp('2026-10-30')],'raw_open':[10.],'raw_high':[11.],'raw_low':[9.],'raw_close':[10.5],'volume_shares':[12300]})
        self.assertEqual(sr.cross_check(old,b),1);b.loc[0,'close']=12
        with self.assertRaises(ValueError):sr.cross_check(old,b)
    def test_revised_factors_reassemble_entire_history(self):
        a=raw('2026-10-29')+raw('2026-10-30')
        f=[{'d':'1900-01-01','f':1},{'d':'2026-10-30','f':2}]
        b=data_v3.assemble(a,f,'2026-10-30')
        self.assertEqual(b.close.iloc[-1],21.);self.assertEqual(b.raw_close.iloc[-1],10.5)
        self.assertEqual(b.close.iloc[0],10.5)
    def test_timezone_cutoff_before_and_after_close(self):
        for when,want in [(datetime(2026,11,2,8,30,tzinfo=CN),'2026-10-30'),(datetime(2026,11,2,15,20,tzinfo=CN),'2026-11-02'),(datetime(2026,11,1,16,tzinfo=CN),'2026-10-30')]:
            with patch.object(data_v3,'datetime') as dt:
                dt.now.return_value=when;self.assertEqual(str(data_v3.latest_completed_day().date()),want)
    def test_blocked_exit_zero_not_success(self):
        self.assertEqual(business_status(0,{'status':'BLOCKED_STALE_DATA'}),'BLOCKED')
        self.assertEqual(business_status(0,{'status':'WAITING_SOURCE_PUBLICATION'}),'BLOCKED')
        self.assertEqual(business_status(0,{'status':'OK_PAPER_ONLY'},False),'NO_NEW_OUTPUT')
        self.assertEqual(business_status(0,{'status':'OK_PAPER_ONLY'}),'SUCCESS')
    def test_unpublished_benchmark_preserves_ranking(self):
        import tempfile,json
        from pathlib import Path
        with tempfile.TemporaryDirectory()as tmp:
            out=Path(tmp)/'reports';out.mkdir();(out/'locks').mkdir()
            old='date,symbol,score\n2026-10-29,sh600000,0.1\n';(out/'latest_ranking.csv').write_text(old)
            data=Path(tmp)/'data';data.mkdir();pd.DataFrame({'symbol':['sh600000']}).to_csv(data/'frozen_universe.csv',index=False)
            error=sr.SourceUnavailable([{'provider':'sina','ok':False,'error':'stale'}])
            with patch.object(refresh,'OUT',out),patch.object(refresh,'D',data),patch.object(refresh,'is_session',return_value=True),patch.object(refresh,'latest_completed_day',return_value=pd.Timestamp('2026-10-30')),patch.object(refresh,'fetch_raw',side_effect=error):
                x=refresh.run()
            self.assertEqual(x['status'],'WAITING_SOURCE_PUBLICATION');self.assertEqual((out/'latest_ranking.csv').read_text(),old)
    def test_coverage_not_liquidity_or_listing_age(self):
        b=pd.DataFrame({'date':pd.to_datetime(['2026-10-30'])})
        fresh,short=coverage_counts({'a':b,'b':b},['a','b'],pd.Timestamp('2026-10-30'))
        self.assertEqual(len(fresh),2);self.assertEqual(len(short),2)
if __name__=='__main__':unittest.main(verbosity=2)
