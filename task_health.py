"""按计划时间/数据日期判断健康，而非只检查文件存在；只读诊断，不交易。"""
import json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
from calendar_v3 import is_session,previous_session
ROOT=Path(__file__).resolve().parent;OUT=ROOT/'reports_v3';LOG=OUT/'task_runs.jsonl';CN=ZoneInfo('Asia/Shanghai')
FILES={'premarket':'daily_status.json','morning':'morning_report.json','open5':'open5_plan.json','intraday':'intraday_latest.json','close':'daily_status.json','verify':'open5_verification_status.json','iteration':'iteration_status.json'}
DUE={'premarket':8*60+40,'morning':9*60,'open5':9*60+50,'intraday':12*60+10,'close':15*60+35,'verify':16*60+40,'iteration':17*60}
def readjson(n):
 try:return json.loads((OUT/n).read_text())
 except Exception:return {}
def run(now=None):
 now=now or datetime.now(CN);today=pd.Timestamp(now.date());rows=[];events=[];issues=[]
 if LOG.exists():
  for line in LOG.read_text().splitlines():
   try:events.append(json.loads(line))
   except Exception:pass
 for job,f in FILES.items():
  p=OUT/f;v=readjson(f);mtime=datetime.fromtimestamp(p.stat().st_mtime,CN)if p.exists()else None
  finishes=[e for e in events if e.get('event')=='finish'and e.get('job')==job];last=finishes[-1]if finishes else {}
  row={'job':job,'file':f,'exists':p.exists(),'mtime':mtime.isoformat()if mtime else None,'status':v.get('status'),'asof':v.get('asof')or v.get('model_asof')or v.get('signal_asof'),'last_run_at':last.get('ended_at'),'last_business_outcome':last.get('business_outcome'),'last_process_exit':last.get('exit_code')}
  try:
   if is_session(today)and now.hour*60+now.minute>=DUE[job]:
    runs_today=[e for e in finishes if str(e.get('started_at',''))[:10]==str(today.date())]
    if not runs_today:issues.append(job+': 计划截止后无今日完成记录（触发/进程层需排查）')
    elif runs_today[-1].get('business_outcome')not in ('SUCCESS','SKIPPED_NON_TRADING_DAY'):issues.append(job+': 今日业务未成功；状态'+str(row['status']))
    if mtime is None or mtime.date()!=now.date():issues.append(job+': 今日报告未生成')
   if job in ('premarket','morning')and now.hour*60+now.minute>=9*60:
    expected=previous_session(today)
    if row['asof']!=str(expected.date()):issues.append(job+': 数据日期不是上一交易日'+str(expected.date()))
  except ValueError as e:issues.append(str(e))
  rows.append(row)
 # 不递归嵌入stdout_tail，防止健康检查日志指数膨胀。
 brief=[{k:e.get(k)for k in ['job','event','run_id','started_at','ended_at','status','business_outcome','exit_code']}for e in events[-30:]]
 out={'checked_at':now.isoformat(),'tasks':rows,'recent_runs':brief,'status':'DEGRADED'if issues else'OK','issues':sorted(set(issues)),'model_or_orders_changed':False}
 (OUT/'health.json').write_text(json.dumps(out,ensure_ascii=False,indent=2));print(json.dumps(out,ensure_ascii=False));return out
if __name__=='__main__':run()
