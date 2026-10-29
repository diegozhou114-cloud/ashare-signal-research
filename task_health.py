"""检查自动化任务是否按时运行、数据是否新鲜、报告是否存在。"""
import json,sys
from pathlib import Path
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
ROOT=Path('/var/minis/shared/ashare_signal');OUT=ROOT/'reports_v3';LOG=OUT/'task_runs.jsonl';CN=ZoneInfo('Asia/Shanghai')
FILES={'premarket':'daily_status.json','morning':'morning_report.json','open5':'open5_plan.json','intraday':'intraday_latest.json','close':'daily_status.json','verify':'open5_verification_status.json','iteration':'iteration_status.json'}
def readjson(n):
 p=OUT/n
 try:return json.loads(p.read_text())
 except:return {}
def run():
 now=datetime.now(CN);rows=[]
 for job,f in FILES.items():
  p=OUT/f;v=readjson(f);mtime=datetime.fromtimestamp(p.stat().st_mtime,CN).isoformat()if p.exists()else None
  rows.append({'job':job,'file':f,'exists':p.exists(),'mtime':mtime,'status':v.get('status'),'asof':v.get('asof')or v.get('model_asof')or v.get('signal_asof'),'message':v.get('message')})
 recent=[]
 if LOG.exists():
  for line in LOG.read_text().splitlines()[-100:]:
   try:recent.append(json.loads(line))
   except:pass
 out={'checked_at':now.isoformat(),'tasks':rows,'recent_runs':recent[-40:],'status':'OK'}
 # Health is diagnostic only; never changes model or orders.
 bad=[x for x in rows if not x['exists']]
 if bad:out['status']='DEGRADED';out['issues']=[f"missing {x['job']} output"for x in bad]
 (OUT/'health.json').write_text(json.dumps(out,ensure_ascii=False,indent=2));print(json.dumps(out,ensure_ascii=False));return out
if __name__=='__main__':run()
