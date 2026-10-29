"""自动任务运行历史摘要。"""
import json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
ROOT=Path('/var/minis/shared/ashare_signal');p=ROOT/'reports_v3/task_runs.jsonl';CN=ZoneInfo('Asia/Shanghai')
def summarize():
 rows=[]
 if p.exists():
  for line in p.read_text().splitlines():
   try:rows.append(json.loads(line))
   except:pass
 out={'generated_at':datetime.now(CN).isoformat(),'total_events':len(rows),'starts':{},'finishes':{},'errors':{},'timeouts':{},'locked':{}}
 for r in rows:
  j=r.get('job','?');event=r.get('event')
  if event=='start':out['starts'][j]=out['starts'].get(j,0)+1
  if event=='finish':
   out['finishes'][j]=out['finishes'].get(j,0)+1
   if r.get('status')=='ERROR':out['errors'][j]=out['errors'].get(j,0)+1
   if r.get('status')=='TIMEOUT':out['timeouts'][j]=out['timeouts'].get(j,0)+1
   if r.get('status')=='SKIPPED_LOCKED':out['locked'][j]=out['locked'].get(j,0)+1
 out['last_runs']={}
 for r in rows:
  if r.get('event')=='finish':out['last_runs'][r.get('job')]=r
 (ROOT/'reports_v3/task_run_summary.json').write_text(json.dumps(out,ensure_ascii=False,indent=2));print(json.dumps(out,ensure_ascii=False));return out
if __name__=='__main__':summarize()
