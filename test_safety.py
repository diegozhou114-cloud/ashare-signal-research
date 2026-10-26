"""安全性与因果性测试；合成数据不用于绩效宣称。"""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
from data_sources import is_main,safe_name
from feature_engine import make_features
from signals import evaluate_quote

class Tests(unittest.TestCase):
    def test_board(self):
        for s in ['sh600000','sh601398','sh603000','sh605001','sz000001','sz001001','sz002001','sz003001']:self.assertTrue(is_main(s),s)
        for s in ['sz300001','sz301001','sh688001','sh689001','bj920001','sh900901','sz200001','sh000300']:self.assertFalse(is_main(s),s)
        for n in ['*ST某某','ST某某','某某退','N新股','C新股']:self.assertFalse(safe_name(n))
    def test_causality(self):
        rng=np.random.default_rng(13);c=np.exp(np.cumsum(rng.normal(0,.01,360)))*10
        b=pd.DataFrame({'close':c,'open':c*.999,'high':c*1.02,'low':c*.98,'volume':rng.integers(10,1000,360)})
        x=make_features(b);b.loc[250:,'close']*=2;b.loc[250:,'volume']*=100
        pd.testing.assert_frame_equal(x.iloc[:250],make_features(b).iloc[:250])
        self.assertFalse(np.isinf(x.to_numpy()).any())
    def test_zero_volume(self):
        b=pd.DataFrame({k:np.ones(300) for k in ['open','close','high','low','volume']});b.volume=0
        self.assertFalse(np.isinf(make_features(b).to_numpy()).any())
    def test_quote_guards(self):
        now=datetime(2026,10,22,10,0,tzinfo=ZoneInfo('Asia/Shanghai'))
        q={'symbol':'sh600000','name':'浦发银行','timestamp':'20261022100000','price':10.,'open':10.,'volume_lots':100,'bid1':9.99,'ask1':10.01,'limit_up':11.,'limit_down':9.}
        self.assertTrue(evaluate_quote(q,now)['buy_ok'])
        stale=dict(q,timestamp='20261021095900');self.assertFalse(evaluate_quote(stale,now)['buy_ok'])
        self.assertFalse(evaluate_quote(dict(q,price=11.),now)['buy_ok'])
        self.assertFalse(evaluate_quote(dict(q,price=9.),now)['sell_ok'])
        self.assertFalse(evaluate_quote(dict(q,volume_lots=0),now)['market_ok'])
        self.assertFalse(evaluate_quote(dict(q,symbol='sz300001'),now)['buy_ok'])
        self.assertFalse(evaluate_quote(None,now)['buy_ok'])
        self.assertFalse(evaluate_quote(q,now.replace(hour=15))['buy_ok'])
if __name__=='__main__':unittest.main(verbosity=2)
