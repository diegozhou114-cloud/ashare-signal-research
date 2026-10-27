"""v3：新浪原始OHLC + 历史后复权乘数。原始股价与总回报研究价格分离。"""
import json,hashlib,os
from pathlib import Path
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor,as_completed
import numpy as np
import pandas as pd
from data_sources import ROOT,CN
import requests
import sys
sys.path.insert(0,str(ROOT))
from calendar_v3 import is_session,previous_session
D=ROOT/'data_v3';D.mkdir(exist_ok=True)

def _get(url,params=None):
    r=requests.get(url,params=params,headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.sina.com.cn/'},timeout=(5,15))
    r.raise_for_status();return r

def atomic_text(p,text):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(text);os.replace(tmp,p)

def latest_completed_day():
    now=datetime.now(CN)
    d=pd.Timestamp(now.date())
    # 早盘阶段不下载当天未完成日线；收盘后只允许已知交易日。
    if now.hour*60+now.minute<15*60+15:
        return previous_session(d) if d.year==2026 else d-pd.Timedelta(days=1)
    if d.year==2026 and not is_session(d):return previous_session(d)
    return d

def assemble(raw,factors,cutoff=None):
    b=pd.DataFrame(raw).rename(columns={'day':'date'})
    need=['date','open','high','low','close','volume']
    if not all(k in b for k in need):raise ValueError('原始日线缺字段')
    b=b[need].copy();b.date=pd.to_datetime(b.date)
    for k in need[1:]:b[k]=pd.to_numeric(b[k],errors='coerce')
    b=b.sort_values('date').drop_duplicates('date')
    if b[need[1:]].isna().any().any():raise ValueError('原始OHLC存在缺失或无效数值')
    if (b[['open','high','low','close']]<=0).any().any():raise ValueError('原始股价非正，不静默删除')
    if ((b.high<b[['open','close','low']].max(axis=1))|(b.low>b[['open','close','high']].min(axis=1))).any():raise ValueError('原价OHLC关系不一致')
    f=pd.DataFrame(factors)
    if not all(k in f for k in ['d','f']):raise ValueError('缺少历史复权因子')
    f['date']=pd.to_datetime(f.d);f['adjust_factor']=pd.to_numeric(f.f,errors='coerce')
    f=f[['date','adjust_factor']].sort_values('date').drop_duplicates('date',keep='last')
    if f.adjust_factor.isna().any()or(f.adjust_factor<=0).any():raise ValueError('复权因子无效')
    b=pd.merge_asof(b,f,on='date',direction='backward')
    if b.adjust_factor.isna().any():raise ValueError('复权因子未覆盖最早原始日线，禁止回填未来因子')
    b['volume_shares']=b['volume'];b['volume']=b.volume_shares/100
    for k in ['open','high','low','close']:
        b['raw_'+k]=b[k];b[k]=b[k]*b.adjust_factor
    # sina此日线不含成交额，不能将复权价*量冒充真实成交额。
    # low*volume <= 实际成交额 <= high*volume；下界用于保守流动性与参与率限制。
    b['amount_lower']=b.raw_low*b.volume_shares;b['amount_upper']=b.raw_high*b.volume_shares
    b['amount']=b.amount_lower;b['amount_kind']='ohlc_volume_lower_bound'
    b['factor_event']=b.adjust_factor.ne(b.adjust_factor.shift(1))&b.adjust_factor.shift(1).notna()
    b['data_source']='sina_raw_x_hfq_factor'
    cutoff=pd.Timestamp(cutoff)if cutoff is not None else latest_completed_day()
    return b[b.date<=cutoff].reset_index(drop=True)

def get_history(sym,refresh=False,cutoff=None):
    p=D/'bars'/f'{sym}.csv';p.parent.mkdir(exist_ok=True)
    if p.exists()and not refresh:
        b=pd.read_csv(p,parse_dates=['date'])
        return b[b.date<=pd.Timestamp(cutoff or latest_completed_day())].reset_index(drop=True)
    rp=D/'raw'/f'{sym}.json';rp.parent.mkdir(exist_ok=True)
    raw=_get('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData',{'symbol':sym,'scale':240,'ma':'no','datalen':1500}).json()
    if not isinstance(raw,list)or not raw:raise ValueError('原始日线为空')
    if sym=='sh000300':
        fac=[{'d':'1900-01-01','f':'1'}];factor_source='index_no_adjustment'
    else:
        text=_get(f'https://finance.sina.com.cn/realstock/company/{sym}/hfq.js').text
        obj=json.JSONDecoder().raw_decode(text[text.index('{'):])[0]
        fac=obj.get('data',[]);factor_source='sina_hfq.js'
    b=assemble(raw,fac,cutoff)
    stamp=datetime.now(CN).isoformat()
    payload={'symbol':sym,'retrieved_at':stamp,'raw':raw,'factor_data':fac,'factor_source':factor_source,'raw_url':'CN_MarketData.getKLineData','cutoff':str(pd.Timestamp(cutoff or latest_completed_day()).date())}
    # 保留下载原文以复核；校验指纹进入审计。
    atomic_text(rp,json.dumps(payload,ensure_ascii=False));atomic_text(p,b.to_csv(index=False))
    return b

def collect_v3(refresh=False,workers=2,cutoff=None):
    up=D/'frozen_universe.csv'
    if not up.exists():
        atomic_text(up,(ROOT/'data/universe_selected.csv').read_text())
        atomic_text(D/'universe_freeze.json',json.dumps({'frozen_at':datetime.now(CN).isoformat(),'selection':'当前主板按当时市值前600；仅向前冻结，未追溯重建历史股票池','pit_history_complete':False},ensure_ascii=False,indent=2))
    u=pd.read_csv(up,dtype={'symbol':str,'code':str});ok={};err={}
    symbols=u.symbol.tolist()+['sh000300']
    with ThreadPoolExecutor(max_workers=workers)as pool:
        jobs={pool.submit(get_history,s,refresh,cutoff):s for s in symbols}
        for i,f in enumerate(as_completed(jobs),1):
            s=jobs[f]
            try:ok[s]=f.result()
            except Exception as e:err[s]=str(e)[:250]
            if i%100==0:print('v3采集',i,'/',len(symbols),'成功',len(ok),flush=True)
    histories=[]
    for s,b in ok.items():
        histories.append({'symbol':s,'bars':len(b),'first':str(b.date.min().date()),'last':str(b.date.max().date()),'hash':hashlib.sha256(b.to_csv(index=False).encode()).hexdigest(),'eligible_history':len(b)>=260,'factor_events':int(b.factor_event.sum())})
    stocks=[s for s in ok if s!='sh000300'];eligible=[s for s in stocks if len(ok[s])>=260]
    manifest={'retrieved_at':datetime.now(CN).isoformat(),'selected':len(u),'downloaded_stocks':len(stocks),'eligible_stocks':len(eligible),'benchmark_available':'sh000300'in ok,'failed':err,'cutoff':str(pd.Timestamp(cutoff or latest_completed_day()).date()),'source':'Sina raw OHLC x historical multiplicative hfq factors','liquidity':'amount字段仅为原始日内最低价*成交股数下界，不是真实成交额','pit_history_complete':False,'histories':histories,'history_gate':len(stocks)==len(u)and'sh000300'in ok}
    atomic_text(D/'coverage.json',json.dumps(manifest,ensure_ascii=False,indent=2))
    print('v3数据覆盖',len(stocks),'/',len(u),'可训练',len(eligible),'失败',len(err),flush=True)
    return u,ok,manifest

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--refresh',action='store_true');p.add_argument('--workers',type=int,default=2);a=p.parse_args();collect_v3(a.refresh,a.workers)
