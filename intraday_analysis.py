"""盘中市场状态与模型排名分化分析；不使用未收盘数据训练。"""
import json
from pathlib import Path
import numpy as np,pandas as pd
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from data_sources import quotes,ROOT,CN
from calendar_v3 import is_session,previous_session
from datetime import datetime
r=pd.read_csv(ROOT/'reports_v3/latest_ranking.csv');u=pd.read_csv(ROOT/'data_v3/frozen_universe.csv',dtype={'symbol':str});q=quotes(u.symbol.tolist());rows=[]
for _,x in r.iterrows():
 z=q.get(str(x.symbol));
 if not z:continue
 p,pc,o=z.get('price'),z.get('prev_close'),z.get('open')
 if p and pc and o:rows.append({**x.to_dict(),'price':p,'chg':p/pc-1,'gap':o/pc-1,'intraday':p/o-1,'amount':z.get('amount_cny')or 0,'quote_time':z.get('timestamp')})
d=pd.DataFrame(rows)
if d.empty:raise RuntimeError('盘中有效报价为空，不能报告成功')
t=d.head(20);t100=d.head(100);idx=quotes(['sh000300','sh000905','sh000852','sh000001','sz399001','sz399006']);out=ROOT/'reports_v3';out.mkdir(exist_ok=True)
summary={'status':'OK_RESEARCH_ONLY','generated_at':d.quote_time.max(),'model_asof':str(r.date.max()),'quote_count':len(d),'market':{s:{'name':z.get('name'),'change_pct':z.get('change_pct'),'amount_cny':z.get('amount_cny'),'quote_time':z.get('timestamp')}for s,z in idx.items()},'pool':{'up':int((d.chg>0).sum()),'down':int((d.chg<0).sum()),'flat':int((d.chg==0).sum()),'up_ratio':float((d.chg>0).mean()),'mean_chg':float(d.chg.mean()),'median_chg':float(d.chg.median()),'mean_intraday':float(d.intraday.mean()),'amount_sum_cny':float(d.amount.sum())},'top20':{'n':len(t),'mean_chg':float(t.chg.mean()),'median_chg':float(t.chg.median()),'up':int((t.chg>0).sum()),'down':int((t.chg<0).sum()),'mean_gap':float(t.gap.mean()),'mean_intraday':float(t.intraday.mean()),'mean_atr14':float(t.atr14.mean()),'over_5pct':int((t.chg>.05).sum())},'top100':{'n':len(t100),'mean_chg':float(t100.chg.mean()),'median_chg':float(t100.chg.median()),'up':int((t100.chg>0).sum()),'down':int((t100.chg<0).sum()),'mean_gap':float(t100.gap.mean()),'mean_intraday':float(t100.intraday.mean()),'mean_atr14':float(t100.atr14.mean()),'over_5pct':int((t100.chg>.05).sum())},'correlations':{'score_vs_current_chg_top100':float(t100.score.corr(t100.chg)),'score_vs_intraday_top100':float(t100.score.corr(t100.intraday)),'score_vs_atr_top100':float(t100.score.corr(t100.atr14)),'chg_vs_atr_top100':float(t100.chg.corr(t100.atr14))},'interpretation':{'today_is_forward_observation':True,'not_training_label':'盘中涨跌不是模型的5交易日标签，不能直接训练或调参。','potential_signal':'高分与当前强势正相关，可能存在短期动量/强势延续信号。','risk_signal':'高分与ATR正相关，存在波动率和追涨暴露；今天只作压力测试。','action':'记录假设，等待完整5交易日结果；不改模型参数、不回写标签、不产生交易指令。'}}
now=datetime.now(CN);today=pd.Timestamp(now.date());expected=previous_session(today)
quote_times=pd.to_datetime(d.quote_time,format='%Y%m%d%H%M%S',errors='coerce').dt.tz_localize(CN)
ages=(pd.Timestamp(now)-quote_times).dt.total_seconds()
minute=now.hour*60+now.minute
live=(9*60+30<=minute<=11*60+30)or(13*60<=minute<15*60)
# 午休期间仅做早盘快照汇总，可允许较旧但同日的报价，不能叫作仍在交易的实时数据。
fresh=quote_times.notna()&(quote_times.dt.date==now.date())
if live:fresh=fresh&(ages>=-30)&(ages<=180)
summary['execution_at']=now.isoformat();summary['expected_model_asof']=str(expected.date());summary['quote_fresh_count']=int(fresh.sum());summary['quote_fresh_ratio']=float(fresh.mean());summary['session']='continuous'if live else 'non_continuous_snapshot'
if pd.Timestamp(r.date.max()).normalize()!=expected or fresh.mean()<.98:
 summary['status']='BLOCKED_STALE_DATA';summary['message']='模型日期不符或报价新鲜度不足，本次数字只保留诊断，不能作为有效盘中结论'
if not is_session(today):summary['status']='NON_TRADING_DAY'
(out/f'intraday_analysis_{pd.Timestamp.now().strftime("%Y%m%d")}.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2));t[['symbol','score','rank_pct','price','chg','gap','intraday','atr14','turnover_proxy','quote_time']].to_csv(out/f'intraday_top20_{pd.Timestamp.now().strftime("%Y%m%d")}.csv',index=False);(out/'intraday_latest.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2));print(json.dumps(summary,ensure_ascii=False))
