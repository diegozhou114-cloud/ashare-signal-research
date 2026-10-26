"""刷新历史并使用已冻结模型评分；不因新数据自动修改模型参数。"""
import os
os.environ['OPENBLAS_NUM_THREADS']='1'
import json,argparse
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor,as_completed
import pandas as pd
import joblib
from data_sources import ROOT,history,universe,CN
from feature_engine import make_features,FEATURE_VERSION
from signals import run_signals

def update(refresh=True):
    cfg=json.loads((ROOT/'config.json').read_text());v=json.loads((ROOT/'reports/validation.json').read_text())
    # joblib仅加载本项目自己保存的可信模型，不加载网上下载的对象。
    bundle=joblib.load(ROOT/'models/bundle.joblib')
    if bundle['feature_version']!=FEATURE_VERSION:raise ValueError('特征版本不匹配，请重新训练验证')
    u=universe(cfg['max_symbols']);bars={};errors={}
    with ThreadPoolExecutor(cfg['workers']) as pool:
        futs={pool.submit(history,s,cfg['history_bars'],refresh):s for s in u.symbol.tolist()+['sh000300']}
        for f in as_completed(futs):
            s=futs[f]
            try:bars[s]=f.result()
            except Exception as e:errors[s]=str(e)[:140]
    if 'sh000300'not in bars or len(bars)<cfg['max_symbols']*.85:raise RuntimeError('历史行情覆盖不足，保留旧报告，不产生新指示')
    b=bars['sh000300'];asof=b.date.max();now=datetime.now(CN)
    if (pd.Timestamp(now.date())-asof).days>5:raise RuntimeError('基准历史数据过期，停止更新')
    fc=bundle['features'];rows=[]
    for s,h in bars.items():
        if s=='sh000300' or len(h)<260 or h.date.max()!=asof:continue
        h=h.sort_values('date').reset_index(drop=True);last=h.iloc[-1]
        turnover=h.amount.tail(20).mean()
        if turnover<cfg['min_daily_turnover_cny'] or last.volume<=0:continue
        x=make_features(h).tail(1)
        score=float(bundle['model'].predict(x[fc].astype('float32'))[0])
        rows.append({'date':asof,'symbol':s,'score':score,'close':float(last.close),'turnover_proxy':float(turnover),'atr14':float(x.atr14.iloc[0])})
    r=pd.DataFrame(rows)
    if len(r)<100:raise RuntimeError('可评分股票不足100只，停止更新')
    r['rank_pct']=r.score.rank(pct=True)*100;r=r.sort_values('score',ascending=False)
    r.to_csv(ROOT/'reports/latest_ranking.csv',index=False)
    v['signal_asof']=str(asof.date());v['last_update']=now.isoformat();v['model_age_days']=(asof-pd.Timestamp(bundle['trained_asof'])).days
    v['benchmark_above_ma60']=bool(b.close.iloc[-1]>=b.close.rolling(60).mean().iloc[-1])
    if v['model_age_days']>45:
        v['gate']['statistical_gate_passed']=False
        msg='模型超过45日未重新验证'
        if msg not in v['gate']['blocking_reasons']:v['gate']['blocking_reasons'].append(msg)
    (ROOT/'reports/validation.json').write_text(json.dumps(v,ensure_ascii=False,indent=2))
    (ROOT/'data/update_audit.json').write_text(json.dumps({'at':now.isoformat(),'source':'Eastmoney hfq history + Tencent quotes','successful_histories':len(bars),'scored':len(r),'errors':errors,'refresh_requested':refresh},ensure_ascii=False,indent=2))
    return run_signals()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--cached',action='store_true',help='仅用已有历史，不请求日线；盘口仍刷新');a=p.parse_args();update(not a.cached)
