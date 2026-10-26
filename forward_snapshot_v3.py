"""前向验证账本：每次运行追加，不回写历史，不自动下单。"""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import json,pandas as pd
from data_v3 import ROOT,D
from data_sources import quotes
LEDGER=ROOT/'reports_v3/forward_ledger.csv';CN=ZoneInfo('Asia/Shanghai')
def append_snapshot():
 r=pd.read_csv(ROOT/'reports_v3/latest_ranking.csv');top=r.head(20).copy();q=quotes(top.symbol.tolist());now=datetime.now(CN)
 rows=[]
 for x in top.itertuples():
  z=q.get(x.symbol,{})
  rows.append({'observed_at':now.isoformat(),'signal_date':str(x.date),'symbol':x.symbol,'score':x.score,'rank_pct':x.rank_pct,'signal_price_adjusted':x.close,'live_price':z.get('price'),'quote_time':z.get('timestamp'),'action':'observe_only','order_allowed':False,'data_status':'v3_paper_only'})
 new=pd.DataFrame(rows);old=pd.read_csv(LEDGER)if LEDGER.exists()else pd.DataFrame(columns=new.columns);pd.concat([old,new],ignore_index=True).to_csv(LEDGER,index=False);print('append',len(new),'rows to',LEDGER)
if __name__=='__main__':append_snapshot()
