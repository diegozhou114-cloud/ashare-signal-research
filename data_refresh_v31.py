"""v3.1数据更新：多源原价+每次刷新因子+统一截止日+整批评分原子发布。"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1');os.environ.setdefault('OMP_NUM_THREADS','1')
import json,hashlib,fcntl,uuid
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor,as_completed
from pathlib import Path
from collections import Counter
import numpy as np
import pandas as pd
import joblib
from data_v3 import D,ROOT,assemble,latest_completed_day,atomic_text
from data_sources import CN
from calendar_v3 import is_session
from feature_engine import make_features,FEATURE_VERSION
from source_router_v3 import fetch_raw,fetch_factors,cross_check,SourceUnavailable
OUT=ROOT/'reports_v3'

def stamp():return datetime.now(CN).isoformat()
def write_status(x):
    atomic_text(OUT/'daily_status.json',json.dumps(x,ensure_ascii=False,indent=2));return x

def update_one(symbol,expected,receipt_dir):
    p=D/'bars'/f'{symbol}.csv';old=pd.read_csv(p,parse_dates=['date'])
    raw,attempts=fetch_raw(symbol,expected)
    overlap=cross_check(old,raw)
    factors=fetch_factors(symbol)  # 每次更新，不能沿用多日前的旧因子。
    historical=old[['date','raw_open','raw_high','raw_low','raw_close','volume_shares']].rename(columns={'date':'day','raw_open':'open','raw_high':'high','raw_low':'low','raw_close':'close','volume_shares':'volume'})
    merged=pd.concat([historical,raw[['day','open','high','low','close','volume']]],ignore_index=True).drop_duplicates('day',keep='last').sort_values('day').tail(1500)
    b=assemble(merged.to_dict('records'),factors,expected)
    provenance=old[['date']].assign(data_source=old.get('data_source','unknown_cached_raw_x_sina_hfq_factor'))
    incoming=raw[['day','source']].rename(columns={'day':'date','source':'data_source'}).copy()
    incoming['data_source']=incoming.data_source+'_x_sina_hfq_factor'
    provenance=pd.concat([provenance,incoming]).drop_duplicates('date',keep='last').set_index('date').data_source
    b['data_source']=b.date.map(provenance)
    if b.date.max()!=expected:raise ValueError('组装后日期错误')
    receipt={'symbol':symbol,'at':stamp(),'expected':str(expected.date()),'provider':attempts[-1]['provider'],'source':str(raw.source.iloc[0]),'attempts':attempts,'overlap_checked':overlap,'factor_refreshed':True,'factor_sha256':hashlib.sha256(json.dumps(factors,sort_keys=True).encode()).hexdigest(),'volume_unit':'shares raw input; lots normalized cache','amount_kind':'ohlc_volume_lower_bound','bars':len(b),'last':str(b.date.max().date())}
    atomic_text(receipt_dir/f'{symbol}.json',json.dumps({'receipt':receipt,'raw_increment':json.loads(raw.to_json(orient='records',date_format='iso')),'factor_data':factors},ensure_ascii=False))
    atomic_text(p,b.to_csv(index=False))
    return b,receipt

def coverage_counts(bars,symbols,expected):
    fresh=[s for s in symbols if s in bars and not bars[s].empty and bars[s].date.max()==expected]
    # 覆盖和可训练/可交易不是同一分母：上市不足260日属于明确排除，不是假装数据缺失。
    short=[s for s in fresh if len(bars[s])<260]
    return fresh,short

def run(workers=4,cached=False):
    OUT.mkdir(exist_ok=True);run_id=datetime.now(CN).strftime('%Y%m%dT%H%M%S')+'_'+uuid.uuid4().hex[:6]
    expected=pd.Timestamp(latest_completed_day()).normalize()
    base={'run_id':run_id,'started_at':stamp(),'updated_at':stamp(),'status':'RUNNING','expected':str(expected.date()),'asof':None,'planned':600,'scored':0,'order_allowed':False,'model_changed':False}
    if not is_session(pd.Timestamp(datetime.now(CN).date())):
        result={'status':'NON_TRADING_DAY','updated_at':stamp(),'order_allowed':False,'message':'非交易日不更新当日排名'}
        atomic_text(OUT/'refresh_skip.json',json.dumps(result,ensure_ascii=False));return result
    lock=open(OUT/'locks/data_refresh.lock','a')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:return dict(base,status='SKIPPED_LOCKED',message='另一更新任务持有共享数据锁')
    write_status(base)
    receipt_dir=D/'receipts'/run_id;receipt_dir.mkdir(parents=True,exist_ok=True)
    try:
        u=pd.read_csv(D/'frozen_universe.csv',dtype={'symbol':str});symbols=u.symbol.tolist();base['planned']=len(u)
        # 基准先探测，来源尚未发布时不浪费600次请求，也不改排名。
        if cached:
            bench=pd.read_csv(D/'bars/sh000300.csv',parse_dates=['date']);preflight=[]
        else:
            try:_,preflight=fetch_raw('sh000300',expected)
            except SourceUnavailable as e:
                return write_status(dict(base,status='WAITING_SOURCE_PUBLICATION',updated_at=stamp(),source_attempts=e.attempts,message='配置的数据源均未给出期望日基准；保留旧排名，等待有限重试'))
            bench,_=update_one('sh000300',expected,receipt_dir)
        if bench.date.max()!=expected:return write_status(dict(base,status='BLOCKED_STALE_BENCHMARK',updated_at=stamp(),asof=str(bench.date.max().date())))
        bars={'sh000300':bench};receipts=[];errors={}
        if cached:
            for s in symbols:
                try:bars[s]=pd.read_csv(D/'bars'/f'{s}.csv',parse_dates=['date'])
                except Exception as e:errors[s]=str(e)[:180]
        else:
            with ThreadPoolExecutor(max_workers=workers)as pool:
                jobs={pool.submit(update_one,s,expected,receipt_dir):s for s in symbols}
                for n,f in enumerate(as_completed(jobs),1):
                    s=jobs[f]
                    try:bars[s],rcpt=f.result();receipts.append(rcpt)
                    except Exception as e:errors[s]=str(e)[:250]
                    if n%100==0:
                        write_status(dict(base,progress=n,downloaded=len(bars)-1,errors_count=len(errors),updated_at=stamp()))
                        print(f'v3.1更新 {n}/{len(symbols)} 成功{len(bars)-1} 失败{len(errors)}',flush=True)
        fresh,short=coverage_counts(bars,symbols,expected)
        coverage=len(fresh)/len(symbols)
        audit={'at':stamp(),'run_id':run_id,'expected':str(expected.date()),'asof':str(bench.date.max().date()),'planned':len(symbols),'fresh':len(fresh),'coverage_ratio':coverage,'short_history':short,'errors':errors,'providers':dict(Counter(x['provider']for x in receipts)),'preflight':preflight,'factor_refresh':'each successful non-cached stock update','cached':cached,'receipt_directory':str(receipt_dir),'live_trading_allowed':False}
        atomic_text(OUT/'source_update_audit.json',json.dumps(audit,ensure_ascii=False,indent=2))
        if coverage<.98:return write_status(dict(base,status='BLOCKED_PARTIAL_DAILY_DATA',updated_at=stamp(),asof=str(expected.date()),fresh=len(fresh),coverage_ratio=coverage,errors=errors,message='有效同日历史覆盖低于98%，不发布排名'))
        bundle=joblib.load(ROOT/'models_v3/bundle.joblib')
        if bundle['feature_version']!=FEATURE_VERSION:raise ValueError('模型特征版本不匹配')
        quality=json.loads((OUT/'validation.json').read_text());exclude=set(quality.get('excluded_quality',[]));rows=[];excluded={}
        cfg=json.loads((ROOT/'config.json').read_text())
        for s in fresh:
            b=bars[s];last=b.iloc[-1]
            if s in exclude:excluded[s]='已登记质量异常';continue
            if len(b)<260:excluded[s]='历史不足260日';continue
            if last.volume<=0:excluded[s]='无有效成交';continue
            turn=float(b.amount.tail(20).mean())
            if not np.isfinite(turn)or turn<cfg['min_daily_turnover_cny']:excluded[s]='流动性下界不足';continue
            x=make_features(b).tail(1)[bundle['features']]
            if x.isna().all(axis=1).iloc[0]:excluded[s]='全部特征缺失';continue
            rows.append({'date':expected,'symbol':s,'close':float(last.close),'raw_close':float(last.raw_close),'score':float(bundle['model'].predict(x.astype('float32'))[0]),'turnover_proxy':turn,'atr14':float(x.atr14.iloc[0])})
        if len(rows)<100:raise ValueError('可评分股票不足100，阻断')
        r=pd.DataFrame(rows);r['rank_pct']=r.score.rank(pct=True)*100;r=r.sort_values('score',ascending=False)
        snapshot=OUT/'ranking_snapshots'/run_id;snapshot.mkdir(parents=True)
        text=r.to_csv(index=False);atomic_text(snapshot/'ranking.csv',text)
        model_sha=hashlib.sha256((ROOT/'models_v3/bundle.joblib').read_bytes()).hexdigest()
        audit.update({'scored':len(r),'excluded':excluded,'ranking_sha256':hashlib.sha256(text.encode()).hexdigest(),'model_sha256':model_sha,'pit_history_complete':False})
        atomic_text(snapshot/'receipt.json',json.dumps(audit,ensure_ascii=False,indent=2));atomic_text(OUT/'source_update_audit.json',json.dumps(audit,ensure_ascii=False,indent=2))
        # 已有验证数字不修改，仅更新信号日期和来源审计。
        quality.update({'signal_asof':str(expected.date()),'last_update':stamp(),'daily_data_eligible':len(r),'daily_data_planned':len(symbols),'daily_status':'FROZEN_MODEL_PAPER_ONLY','daily_errors':errors,'latest_source_audit':audit,'benchmark_above_ma60':bool(bench.close.iloc[-1]>=bench.close.rolling(60).mean().iloc[-1])})
        quality['gate']['live_trading_approved']=False;quality['gate']['execution_mode']='paper_only'
        atomic_text(OUT/'latest_ranking.csv',text);atomic_text(OUT/'validation.json',json.dumps(quality,ensure_ascii=False,indent=2))
        return write_status(dict(base,status='OK_PAPER_ONLY',updated_at=stamp(),asof=str(expected.date()),fresh=len(fresh),coverage_ratio=coverage,eligible=len(r),scored=len(r),ranked=len(r),errors=errors,excluded=excluded,providers=audit['providers'],model_sha256=model_sha,ranking_snapshot=str(snapshot),message='多源日线与新鲜复权因子校验完成；只更新评分，不重训不交易'))
    except Exception as e:
        write_status(dict(base,status='ERROR_BLOCKED',updated_at=stamp(),message=str(e)[:600]));raise
    finally:fcntl.flock(lock,fcntl.LOCK_UN);lock.close()

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--workers',type=int,default=4);p.add_argument('--cached',action='store_true');a=p.parse_args();print(json.dumps(run(a.workers,a.cached),ensure_ascii=False,indent=2))
