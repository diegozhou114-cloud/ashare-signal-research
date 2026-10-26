import unittest
import numpy as np,pandas as pd
from execution_v3 import simulate,_Account,_config
class T(unittest.TestCase):
 def setUp(self):
  self.d=pd.date_range('2024-01-02',periods=12,freq='B')
  def bar(base=10,raw=None,vol=100000):
   raw=np.full(12,base)if raw is None else np.asarray(raw,float)
   return pd.DataFrame({'date':self.d,'open':raw,'close':raw,'raw_open':raw,'raw_close':raw,'adjust_factor':1.,'amount':vol*raw,'volume':vol,'high':raw*1.01,'low':raw*.99})
  self.b={'sh600000':bar(),'sh600001':bar(20)}
  self.pd=pd.DataFrame([{'date':x,'symbol':s,'score':2 if s=='sh600000' else 1}for x in self.d[:-1]for s in self.b])
 def test_lot_cash_fee_and_benchmark(self):
  m,e,o=simulate(self.pd,self.b,self.d,config={'initial_cash':1000,'top_k':1,'max_participation':1})
  self.assertTrue((e.cash_strategy>=0).all());self.assertTrue((o.filled_qty.dropna()%100==0).all())
  self.assertIn('benchmark',m);self.assertGreaterEqual(m['strategy']['orders'],1)
 def test_t1_and_no_today_volume_lookahead(self):
  p=self.pd.iloc[:2].copy();p.loc[:,'score']=1
  b={k:v.copy()for k,v in self.b.items()};b['sh600000'].loc[1,'amount']=0
  m,e,o=simulate(p,b,self.d,config={'initial_cash':100000,'top_k':1,'max_participation':1})
  buys=o[(o.portfolio=='strategy')&(o.side=='buy')];self.assertTrue(len(buys)>0)
  # a fill from day 2 cannot be sold on its same execution date
  same=o[(o.portfolio=='strategy')&(o.side=='sell')&(o.date==buys.date.iloc[0])]
  self.assertTrue((same.filled_qty==0).all())
 def test_suspended_and_unknown_large_gap_block(self):
  b={k:v.copy()for k,v in self.b.items()};b['sh600000']['is_suspended']=False;b['sh600000'].loc[1,'is_suspended']=True
  b['sh600001'].loc[1,'open']=20*1.08;b['sh600001'].loc[1,'raw_open']=20*1.08
  m,e,o=simulate(self.pd.iloc[:3],b,self.d,config={'initial_cash':100000,'top_k':2,'max_participation':1})
  self.assertTrue(((o.status=='blocked')&(o.reason.isin(['suspended','limit_or_unknown_gap']))).any())
 def test_no_hfq_without_raw(self):
  bad={k:v.drop(columns=['raw_open','raw_close','adjust_factor'])for k,v in self.b.items()}
  with self.assertRaises(ValueError):simulate(self.pd,bad,self.d)
 def test_factor_change_no_explosion(self):
  b={k:v.copy()for k,v in self.b.items()};x=b['sh600000'];x.loc[5:,'adjust_factor']=2.;x.loc[5:,'open']=10.;x.loc[5:,'close']=10.;x.loc[5:,'raw_open']=5.;x.loc[5:,'raw_close']=5.
  m,e,o=simulate(self.pd,b,self.d,config={'initial_cash':100000,'top_k':1,'max_participation':1})
  self.assertLess(abs(m['strategy']['cumulative_return']),.2)
if __name__=='__main__':unittest.main(verbosity=2)
