"""每日v3冻结模型更新：刷新已完成日线、重新评分、追加纸面快照；不训练、不下单。"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1');os.environ.setdefault('OMP_NUM_THREADS','1')
import json,argparse
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor,as_completed
import pandas as pd
import joblib
from calendar_v3 import is_session,previous_session
from data_v3 import D,ROOT,get_history
from feature_engine import make_features,FEATURE_VERSION
from forward_snapshot_v3 import append_snapshot

def run(refresh=True,workers=2):
 cfg=json.loads((ROOT/'config.json').read_text());bundle=joblib.load(ROOT/'models_v3/bundle.joblib')
 if bundle.get('feature_version')!=FEATURE_VERSION:raise RuntimeError('冻结模型与特征版本不一致，停止更新')
 u=pd.read_csv(D/'frozen_universe.csv',dtype={'symbol':str});bars={};errors={}
 with ThreadPoolExecutor(max_workers=workers) as pool:
  jobs={pool.submit(get_history,s,refresh):s for s in u.symbol.tolist()+['sh000300']}
  for f in as_completed(jobs):
   s=jobs[f]
   try:bars[s]=f.result()
   except Exception as e:errors[s]=str(e)[:180]
 if 'sh000300' not in bars:raise RuntimeError('基准历史缺失，阻断每日评分')
 asof=bars['sh000300'].date.max()
 today=pd.Timestamp(datetime.now().date())
 now_min=datetime.now().hour*60+datetime.now().minute
 if today.year==2026 and now_min>=15*60+15 and is_session(today):expected=today
 else:expected=previous_session(today) if today.year==2026 else asof
 if asof!=expected:
  status={'updated_at':datetime.now().isoformat(),'status':'BLOCKED_STALE_OR_MISSING_SESSION','asof':str(asof.date()),'expected':str(expected.date()),'eligible':0,'planned':len(u),'errors':errors,'message':'最新基准不是最近已完成交易日，不更新排名'}
  (ROOT/'reports_v3/daily_status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2));print(json.dumps(status,ensure_ascii=False));return status
 eligible=[];rows=[]
 for s in u.symbol.tolist():
  b=bars.get(s)
  if b is None or len(b)<260 or b.date.max()!=asof:continue
  x=make_features(b).tail(1);last=b.iloc[-1]
  if x[bundle['features']].isna().all(axis=1).iloc[0]:continue
  score=float(bundle['model'].predict(x[bundle['features']].astype('float32'))[0])
  turnover=float(b.amount.tail(20).mean())
  if turnover<cfg['min_daily_turnover_cny'] or last.volume<=0:continue
  eligible.append(s);rows.append({'date':asof,'symbol':s,'score':score,'close':float(last.close),'turnover_proxy':turnover,'atr14':float(x.atr14.iloc[0])})
 if len(eligible)<len(u)*.98:
  status={'updated_at':datetime.now().isoformat(),'status':'BLOCKED_PARTIAL_DAILY_DATA','asof':str(asof.date()),'eligible':len(eligible),'planned':len(u),'errors':errors,'message':'当日历史覆盖低于98%，不更新排名、不产生纸面交易指示'}
  (ROOT/'reports_v3/daily_status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2));print(json.dumps(status,ensure_ascii=False));return status
 r=pd.DataFrame(rows);r['rank_pct']=r.score.rank(pct=True)*100;r=r.sort_values('score',ascending=False);r.to_csv(ROOT/'reports_v3/latest_ranking.csv',index=False)
 v=json.loads((ROOT/'reports_v3/validation.json').read_text());v['signal_asof']=str(asof.date());v['last_update']=datetime.now().isoformat();v['daily_data_eligible']=len(eligible);v['daily_data_planned']=len(u);v['daily_errors']=errors;v['daily_status']='FROZEN_MODEL_PAPER_ONLY';v['gate']['live_trading_approved']=False;v['gate']['execution_mode']='paper_only'
 (ROOT/'reports_v3/validation.json').write_text(json.dumps(v,ensure_ascii=False,indent=2))
 status={'updated_at':datetime.now().isoformat(),'status':'OK_PAPER_ONLY','asof':str(asof.date()),'eligible':len(eligible),'planned':len(u),'ranked':len(r),'errors':len(errors),'gate':v['gate']}
 (ROOT/'reports_v3/daily_status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2));snap=append_snapshot();status['snapshot_rows']=len(snap)if hasattr(snap,'__len__')else None;print(json.dumps(status,ensure_ascii=False));return status
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--cached',action='store_true');p.add_argument('--workers',type=int,default=2);a=p.parse_args();run(not a.cached,a.workers)
