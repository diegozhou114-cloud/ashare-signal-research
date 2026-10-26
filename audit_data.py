"""缓存质量检查；只检查，不修正/填补历史价格。"""
from pathlib import Path
import json
import pandas as pd
from data_sources import ROOT
rows=[]
for p in (ROOT/'data/bars_hfq').glob('*.csv'):
    b=pd.read_csv(p,parse_dates=['date']);r=b.close.pct_change(fill_method=None)
    bad=((b.high+1e-6<b[['open','close']].max(axis=1))|(b.low-1e-6>b[['open','close']].min(axis=1))|(b.high<b.low)).sum()
    rows.append({'symbol':p.stem,'bars':len(b),'first':str(b.date.min().date()),'last':str(b.date.max().date()),'duplicate_dates':int(b.date.duplicated().sum()),'ohlc_inconsistent':int(bad),'returns_over_25pct':int((r.abs()>.25).sum()),'max_absolute_return':float(r.abs().max())})
d=pd.DataFrame(rows);d.to_csv(ROOT/'reports/data_quality.csv',index=False)
summary={'histories':len(d),'ohlc_inconsistent_rows':int(d.ohlc_inconsistent.sum()),'duplicate_dates':int(d.duplicate_dates.sum()),'histories_with_return_over_25pct':int((d.returns_over_25pct>0).sum()),'warning':'25%阈值为异常提醒，不直接删行；需排查上市初期、复权、历史特殊涨跌幅、长停牌复牌等原因。'}
(ROOT/'reports/data_quality.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2));print(json.dumps(summary,ensure_ascii=False))
