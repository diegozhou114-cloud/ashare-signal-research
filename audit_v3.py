"""v3数据质检与跨来源验证；不靠静默删价格掩盖错误。"""
import json
import numpy as np
import pandas as pd
from data_v3 import ROOT,D,atomic_text
from data_sources import quotes

def audit():
    cov=json.loads((D/'coverage.json').read_text());rows=[];fatal=[]
    for p in (D/'bars').glob('*.csv'):
        b=pd.read_csv(p,parse_dates=['date']);r=b.close.pct_change(fill_method=None)
        age=np.arange(len(b));seasoned=(age>=250)&(r.abs()>.25)
        f=b.adjust_factor.pct_change(fill_method=None)
        # 原价跳空可能除权，研究总回报不能仍有无法解释的极端跳变。
        badohlc=((b.raw_high<b[['raw_open','raw_close']].max(axis=1))|(b.raw_low>b[['raw_open','raw_close']].min(axis=1))).sum()
        mismatch=0
        rawfile=D/'raw'/f'{p.stem}.json'
        raw=json.loads(rawfile.read_text());events=raw.get('factor_data',[])
        eventdates=[str(x['d'])for x in events if str(x['d'])!='1900-01-01']
        row={'symbol':p.stem,'bars':len(b),'first':str(b.date.min().date()),'last':str(b.date.max().date()),'duplicates':int(b.date.duplicated().sum()),'bad_ohlc':int(badohlc),'seasoned_abs_return_over_25pct':int(seasoned.sum()),'factor_min':float(b.adjust_factor.min()),'factor_max':float(b.adjust_factor.max()),'nonpositive_prices':int((b[['open','high','low','close','raw_open','raw_high','raw_low','raw_close']]<=0).any(axis=1).sum()),'missing_numeric':int(b[['open','high','low','close','volume_shares','adjust_factor']].isna().any(axis=1).sum())}
        rows.append(row)
        if row['duplicates']or row['bad_ohlc']or row['nonpositive_prices']or row['missing_numeric']:fatal.append(p.stem)
    frame=pd.DataFrame(rows)
    checksyms=[s for s in ['sh600000','sh601398','sh601225','sz000001','sz000858','sh600519']if (D/'bars'/f'{s}.csv').exists()]
    checks=[];qs=quotes(checksyms)
    for s in checksyms:
        b=pd.read_csv(D/'bars'/f'{s}.csv');q=qs.get(s)
        if q and (q.get('prev_close')or 0)>0:
            diff=abs(b.raw_close.iloc[-1]-q['prev_close'])
            checks.append({'symbol':s,'raw_close_last_completed':float(b.raw_close.iloc[-1]),'tencent_prev_close':q.get('prev_close'),'quote_time':q.get('timestamp'),'difference':float(diff),'pass':bool(diff<=max(.011,.003*float(q['prev_close'])))})
    passed=bool(cov['history_gate'])and not fatal and all(c['pass']for c in checks)and len(checks)>=3
    result={'coverage':{k:v for k,v in cov.items()if k!='histories'},'histories_checked':len(rows),'fatal_symbols':fatal,'cross_source_checks':checks,'data_gate':passed,'unexplained_seasoned_return_symbols':frame.loc[frame.seasoned_abs_return_over_25pct>0,'symbol'].tolist(),'note':'跨来源只核对最新原始收盘，不证明全部历史正确；极端收益证券额外禁止交易并列入审查；未恢复PIT历史ST。'}
    out=ROOT/'reports_v3';out.mkdir(exist_ok=True)
    frame.to_csv(out/'data_quality.csv',index=False);atomic_text(out/'data_quality.json',json.dumps(result,ensure_ascii=False,indent=2))
    print(json.dumps(result,ensure_ascii=False,indent=2));return result
if __name__=='__main__':audit()
