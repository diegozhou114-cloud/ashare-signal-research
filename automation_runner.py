"""可靠自动化任务入口：互斥、超时、运行日志、数据状态；不自动交易。"""
import os,sys,json,time,re,fcntl,subprocess,traceback
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
ROOT=Path('/var/minis/shared/ashare_signal');OUT=ROOT/'reports_v3';LOG=OUT/'task_runs.jsonl';LOCKDIR=OUT/'locks';LOCKDIR.mkdir(parents=True,exist_ok=True);CN=ZoneInfo('Asia/Shanghai')
PY=sys.executable
JOBS={
 'premarket':([PY,str(ROOT/'incremental_update_v3.py'),'--workers','4'],300),
 'morning':([PY,str(ROOT/'morning_report_v3.py')],120),
 'open5':([PY,str(ROOT/'open5_plan_v3.py')],120),
 'intraday':([PY,str(ROOT/'intraday_analysis.py')],180),
 'close':([PY,str(ROOT/'update_v3.py'),'--workers','2'],900),
 'verify':([PY,str(ROOT/'verify_open5_v3.py')],120),
 'iteration':([PY,str(ROOT/'iteration_controller.py')],120),
 'health':([PY,str(ROOT/'task_health.py')],60),
 'summary':([PY,str(ROOT/'task_run_summary.py')],60),
}
FILES={'premarket':'daily_status.json','morning':'morning_report.json','open5':'open5_plan.json','intraday':'intraday_latest.json','close':'daily_status.json','verify':'open5_verification_status.json','iteration':'iteration_status.json','health':'health.json'}
def redact(s):return re.sub(r'(github_pat_|ghp_|gho_)[A-Za-z0-9_\-]+',r'\1[REDACTED]',s or '')
def append(obj):
 LOG.parent.mkdir(exist_ok=True);line=json.dumps(obj,ensure_ascii=False)+'\n'
 with open(LOG,'a',encoding='utf-8') as f:
  fcntl.flock(f,fcntl.LOCK_EX);f.write(line);f.flush();os.fsync(f.fileno());fcntl.flock(f,fcntl.LOCK_UN)
def read_status(job):
 p=OUT/FILES[job]
 if not p.exists():return {'file':str(p),'exists':False}
 try:
  x=json.loads(p.read_text());return {'file':str(p),'exists':True,'status':x.get('status'),'asof':x.get('asof')or x.get('model_asof')or x.get('signal_asof'),'eligible':x.get('eligible')or x.get('daily_data_eligible'),'message':x.get('message')}
 except Exception as e:return {'file':str(p),'exists':True,'parse_error':str(e)}
def run(job):
 if job not in JOBS:raise SystemExit('unknown job: '+job)
 runid=datetime.now(CN).strftime('%Y%m%dT%H%M%S%z')+'_'+job;lockpath=LOCKDIR/(job+'.lock');lock=open(lockpath,'w')
 try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:
  append({'event':'finish','run_id':runid,'job':job,'started_at':datetime.now(CN).isoformat(),'ended_at':datetime.now(CN).isoformat(),'status':'SKIPPED_LOCKED','exit_code':75});print(json.dumps({'status':'SKIPPED_LOCKED','job':job}));return 75
 cmd,timeout=JOBS[job];started=datetime.now(CN);t=time.monotonic();append({'event':'start','run_id':runid,'job':job,'started_at':started.isoformat(),'command':cmd,'timeout_seconds':timeout})
 rc=None;out='';err='';status='ERROR'
 try:
  p=subprocess.run(cmd,cwd=str(ROOT),capture_output=True,text=True,timeout=timeout,env={**os.environ,'PYTHONUNBUFFERED':'1','PYTHONPATH':str(ROOT)})
  rc=p.returncode;out=redact(p.stdout[-4000:]);err=redact(p.stderr[-2000:]);status='OK' if rc==0 else 'ERROR'
 except subprocess.TimeoutExpired as e:
  rc=124;out=redact((e.stdout or '')[-2000:] if isinstance(e.stdout,str) else '');err='TIMEOUT '+redact(str(e));status='TIMEOUT'
 except Exception as e:
  rc=1;err=redact(repr(e)+'\n'+traceback.format_exc()[-1500:]);status='ERROR'
 st=read_status(job);end=datetime.now(CN);entry={'event':'finish','run_id':runid,'job':job,'started_at':started.isoformat(),'ended_at':end.isoformat(),'duration_seconds':round(time.monotonic()-t,2),'exit_code':rc,'status':status,'file_status':st,'stdout_tail':out,'stderr_tail':err}
 append(entry);print(json.dumps(entry,ensure_ascii=False));return int(rc or 0)
if __name__=='__main__':
 if len(sys.argv)!=2:raise SystemExit('usage: automation_runner.py '+ '|'.join(JOBS))
 raise SystemExit(run(sys.argv[1]))
