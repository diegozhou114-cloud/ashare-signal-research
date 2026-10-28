"""快速增量更新：只拉最近20根新浪原始日线，沿用已保存HFQ因子；用于早盘日期更新，不重训。"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1');os.environ.setdefault('OMP_NUM_THREADS','1')
import json,argparse,requests
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor,as_completed
import pandas as pd
from data_v3 import D,ROOT,assemble,atomic_text,latest_completed_day
from feature_engine import make_features,FEATURE_VERSION
import joblib
from calendar_v3 import is_session,previous_session

def one(s,cutoff):
 p=D/'bars'/f'{s}.csv'; rp=D/'raw'/f'{s}.json'
 if not p.exists() or not rp.exists():raise RuntimeError('缺少旧缓存，需全量采集')
 old=pd.read_csv(p,parse_dates=['date']); payload=json.loads(rp.read_text());factors=payload.get('factor_data',[])
 r=requests.get('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData',params={'symbol':s,'scale':240,'ma':'no','datalen':25},headers={'User-Agent':'Mozilla/5.0'},timeout=(5,15));r.raise_for_status();raw=r.json()
 if not isinstance(raw,list)or not raw:raise RuntimeError('增量原始日线为空')
 new=assemble(raw,factors,cutoff);merged=pd.concat([old,new],ignore_index=True).drop_duplicates('date',keep='last').sort_values('date').tail(1500).reset_index(drop=True)
 atomic_text(p,merged.to_csv(index=False));payload['raw_incremental']=raw;payload['incremental_at']=datetime.now().isoformat();atomic_text(rp,json.dumps(payload,ensure_ascii=False));return merged

def run(workers=4):
 cfg=json.loads((ROOT/'config.json').read_text());u=pd.read_csv(D/'frozen_universe.csv',dtype={'symbol':str});today=pd.Timestamp(datetime.now().date());cutoff=latest_completed_day();expected=previous_session(today) if today.year==2026 else cutoff
 if today.year==2026 and not is_session(today):expected=previous_session(today)
 bars={};err={};syms=u.symbol.tolist()+['sh000300']
 with ThreadPoolExecutor(max_workers=workers)as pool:
  jobs={pool.submit(one,s,cutoff):s for s in syms}
  for f in as_completed(jobs):
   s=jobs[f]
   try:bars[s]=f.result()
   except Exception as e:err[s]=str(e)[:160]
 if 'sh000300' not in bars:raise RuntimeError('增量基准失败')
 asof=bars['sh000300'].date.max();status={'updated_at':datetime.now().isoformat(),'status':'BLOCKED_STALE_OR_MISSING_SESSION','asof':str(asof.date()),'expected':str(expected.date()),'eligible':0,'planned':len(u),'errors':err}
 if asof!=expected or len(bars)<len(syms)*.98:
  status['message']='增量覆盖或日期不满足，不更新排名';(ROOT/'reports_v3/daily_status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2));print(json.dumps(status,ensure_ascii=False));return status
 bundle=joblib.load(ROOT/'models_v3/bundle.joblib');rows=[];eligible=[]
 for s in u.symbol.tolist():
  b=bars.get(s)
  if b is None or len(b)<260 or b.date.max()!=asof:continue
  x=make_features(b).tail(1)
  if x[bundle['features']].isna().all(axis=1).iloc[0]:continue
  last=b.iloc[-1];turn=float(b.amount.tail(20).mean())
  if turn<cfg['min_daily_turnover_cny'] or last.volume<=0:continue
  eligible.append(s);rows.append({'date':asof,'symbol':s,'score':float(bundle['model'].predict(x[bundle['features']].astype('float32'))[0]),'close':float(last.close),'turnover_proxy':turn,'atr14':float(x.atr14.iloc[0])})
 if len(eligible)<len(u)*.98:
  status.update({'message':'增量有效股票低于98%，不更新排名','eligible':len(eligible)});(ROOT/'reports_v3/daily_status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2));print(json.dumps(status,ensure_ascii=False));return status
 r=pd.DataFrame(rows);r['rank_pct']=r.score.rank(pct=True)*100;r.sort_values('score',ascending=False).to_csv(ROOT/'reports_v3/latest_ranking.csv',index=False)
 v=json.loads((ROOT/'reports_v3/validation.json').read_text());v.update({'signal_asof':str(asof.date()),'last_update':datetime.now().isoformat(),'daily_data_eligible':len(eligible),'daily_data_planned':len(u),'daily_errors':err,'daily_status':'FROZEN_MODEL_PAPER_ONLY'});v['gate']['live_trading_approved']=False;v['gate']['execution_mode']='paper_only';(ROOT/'reports_v3/validation.json').write_text(json.dumps(v,ensure_ascii=False,indent=2))
 status.update({'status':'OK_PAPER_ONLY','message':'增量更新完成','eligible':len(eligible),'ranked':len(r),'errors':len(err)});(ROOT/'reports_v3/daily_status.json').write_text(json.dumps(status,ensure_ascii=False,indent=2));print(json.dumps(status,ensure_ascii=False));return status
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--workers',type=int,default=4);a=p.parse_args();run(a.workers)
