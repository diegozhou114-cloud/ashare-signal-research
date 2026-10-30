"""开盘后5分钟计划：仅读取实时快照和上一交易日模型排名，追加不可回写纸面订单账本。"""
import json,html
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import pandas as pd
from data_sources import ROOT,quotes
D=ROOT/'data_v3'
from calendar_v3 import is_session,previous_session
CN=ZoneInfo('Asia/Shanghai')
LEDGER=ROOT/'reports_v3/open5_plan_ledger.csv'

def run():
 now=datetime.now(CN);out=ROOT/'reports_v3';out.mkdir(exist_ok=True);today=pd.Timestamp(now.date())
 result={'generated_at':now.isoformat(),'status':'BLOCKED','execution_mode':'paper_only','order_allowed':False,'plans':[],'window':'09:35-09:50','warning':'开盘后5分钟计划的延迟安全窗口；不自动下单，不构成个性化投资建议。'}
 try:
  if not is_session(today):result.update({'status':'NON_TRADING_DAY','message':'今天不是已知交易日'});return save(result,out)
  if now.hour*60+now.minute<9*60+35:result.update({'status':'TOO_EARLY','message':'尚未到开盘后5分钟'});return save(result,out)
  if now.hour*60+now.minute>9*60+50:result.update({'status':'MISSED_WINDOW','message':'已超过09:50安全窗口，不补造计划'});return save(result,out)
  v=json.loads((out/'validation.json').read_text());gate=v.get('gate',{});rank=pd.read_csv(out/'latest_ranking.csv');u=pd.read_csv(D/'frozen_universe.csv',dtype={'symbol':str});names=dict(zip(u.symbol,u.name));prev=previous_session(today);asof=pd.Timestamp(rank.date.max()).normalize()
  if asof!=prev:result.update({'status':'STALE_MODEL','message':f'模型最新日期{asof.date()}不是上一交易日{prev.date()}'});return save(result,out)
  syms=rank.head(20).symbol.astype(str).tolist();q=quotes(syms);rows=[]
  for x in rank.head(10).itertuples():
   s=str(x.symbol);z=q.get(s);flags=[];action='仅观察：模型门槛未通过' 
   if not z:flags.append('缺少腾讯实时盘口')
   else:
    px=z.get('price');pc=z.get('prev_close');up=z.get('limit_up')or 0;dn=z.get('limit_down')or 0;chg=(px/pc-1)if px and pc else None
    if chg is not None and chg>0.03:flags.append('开盘后涨幅超过3%，不追高')
    if up and px>=up-.01:flags.append('接近涨停，禁止追买')
    if dn and px<=dn+.01:flags.append('接近跌停，不做卖出假设')
    if z.get('volume_lots',0)<=0:flags.append('无成交或疑似停牌')
    if gate.get('statistical_gate_passed') and gate.get('live_trading_approved') and not flags:action='纸面买入计划候选，仍需人工复核'
   rows.append({'plan_date':str(today.date()),'signal_date':str(asof.date()),'symbol':s,'name':names.get(s,s),'rank_pct':round(float(x.rank_pct),2),'score':round(float(x.score),6),'last_close_adjusted':round(float(x.close),4),'live_price':z.get('price')if z else None,'quote_time':z.get('timestamp')if z else None,'change_from_prev':round((z['price']/z['prev_close']-1),4)if z and z.get('price')and z.get('prev_close')else None,'paper_target_weight':0,'action':action,'order_allowed':False,'risk_flags':flags})
  result.update({'status':'OK_PAPER_ONLY','model_gate':gate,'model_asof':str(asof.date()),'plans':rows,'message':'已按开盘后5分钟实时盘口生成计划；所有目标权重为0，未通过门槛不产生投资指令。'})
  return save(result,out)
 except Exception as e:result.update({'status':'ERROR_BLOCKED','message':str(e)});return save(result,out)

def save(result,out):
 now=datetime.now(CN);p=out/'open5_plan.json';p.write_text(json.dumps(result,ensure_ascii=False,indent=2));
 rows=result.get('plans',[]);df=pd.DataFrame(rows);old=pd.read_csv(LEDGER)if LEDGER.exists()else pd.DataFrame();pd.concat([old,df],ignore_index=True).to_csv(LEDGER,index=False)
 md=['# 开盘后5分钟研究计划','',f"生成时间：{result['generated_at']}",f"状态：{result['status']}",'','> 仅纸面计划，不自动下单；所有目标权重为0。','', '|代码|名称|模型排名|开盘后价格|较昨收|计划|风险标记|','|---|---|---:|---:|---:|---|---|']
 for r in rows:md.append(f"|{r['symbol']}|{r['name']}|{r['rank_pct']}|{r['live_price']}|{r['change_from_prev']}|{r['action']}|{'；'.join(r['risk_flags'])}|")
 md+=['','## 账本','本次计划已追加到 `open5_plan_ledger.csv`，后续只追加验证结果，不回写原计划。','买入计划不会转化为真实委托；模型门槛、数据完整性和PIT限制未解决前，禁止自动交易。']
 (out/'open5_plan.md').write_text('\n'.join(md));return result
if __name__=='__main__':print(json.dumps(run(),ensure_ascii=False,indent=2))
