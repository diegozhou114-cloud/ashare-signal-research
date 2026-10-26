"""对开盘后五分钟纸面计划做事后验证；不回写原计划，不产生订单。"""
import json
from pathlib import Path
import pandas as pd
from calendar_v3 import sessions_2026
from data_v3 import D,ROOT
LEDGER=ROOT/'reports_v3/open5_plan_ledger.csv';OUT=ROOT/'reports_v3/open5_verification.csv'
def run():
 if not LEDGER.exists():return {'status':'NO_LEDGER','verified':0}
 plans=pd.read_csv(LEDGER);rows=[];sessions=sessions_2026('2026-01-01','2026-12-31');spos={d:i for i,d in enumerate(sessions)}
 for key,g in plans.groupby(['plan_date','symbol'],dropna=False):
  plan_date,sym=key
  if pd.isna(plan_date) or sym=='':continue
  d=pd.Timestamp(plan_date);i=spos.get(d)
  if i is None or i+5>=len(sessions):continue
  end=sessions[i+5];p=D/'bars'/f'{sym}.csv'
  if not p.exists():continue
  b=pd.read_csv(p,parse_dates=['date']).set_index('date')
  r=g.iloc[-1];live=pd.to_numeric(r.get('live_price'),errors='coerce');sf=pd.to_numeric(b['adjust_factor'],errors='coerce')
  if pd.isna(live) or live<=0 or d not in b.index or end not in b.index:continue
  entry_factor=float(sf.loc[d-pd.Timedelta(days=1):].iloc[0]) if len(sf.loc[:d]) else float(sf.loc[d])
  exit_factor=float(sf.loc[end]);ret=float(b.loc[end,'raw_close']*exit_factor/(live*entry_factor)-1)
  rows.append({'plan_date':str(d.date()),'symbol':sym,'name':r.get('name',''),'signal_date':r.get('signal_date',''),'rank_pct':r.get('rank_pct'),'score':r.get('score'),'entry_reference_raw':live,'exit_date':str(end.date()),'exit_raw_close':float(b.loc[end,'raw_close']),'total_return_proxy':ret,'paper_order_allowed':False,'verification':'completed_total_return_proxy','method':'raw_live_price_to_5th_session_raw_close_with_hfq_factor'})
 new=pd.DataFrame(rows);old=pd.read_csv(OUT)if OUT.exists()else pd.DataFrame();
 if not new.empty:
  oldkeys=set(zip(old.get('plan_date',[]),old.get('symbol',[]))) if not old.empty else set();new=new[~new.apply(lambda x:(x.plan_date,x.symbol)in oldkeys,axis=1)];pd.concat([old,new],ignore_index=True).to_csv(OUT,index=False)
 out={'status':'OK','verified':len(new),'total_records':len(pd.read_csv(OUT))if OUT.exists()else 0}
 (ROOT/'reports_v3/open5_verification_status.json').write_text(json.dumps(out,ensure_ascii=False,indent=2));print(json.dumps(out,ensure_ascii=False));return out
if __name__=='__main__':run()
