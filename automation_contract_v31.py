"""运行结果语义与数据依赖：退出码0不代表业务成功。"""
import json
from datetime import datetime
from pathlib import Path
import pandas as pd
from calendar_v3 import previous_session,is_session
from data_sources import CN
from data_v3 import latest_completed_day
ROOT=Path(__file__).resolve().parent;OUT=ROOT/'reports_v3'
def read(path):
    try:return json.loads(Path(path).read_text())
    except Exception:return {}
def business_status(exit_code,file_status,new_output=True):
    if exit_code==124:return 'TIMEOUT'
    if exit_code:return 'ERROR'
    if not new_output:return 'NO_NEW_OUTPUT'
    s=(file_status or {}).get('status')
    if s in ('OK','OK_PAPER_ONLY','OK_RESEARCH_ONLY'):return 'SUCCESS'
    if s=='NON_TRADING_DAY':return 'SKIPPED_NON_TRADING_DAY'
    if s in ('DEGRADED','MISSED_WINDOW','STALE_MODEL','RUNNING')or (s and any(s.startswith(p)for p in ('BLOCKED','ERROR','WAITING','CANDIDATE_'))):return 'BLOCKED'
    return 'UNVERIFIED_OUTPUT'
def need_refresh(now=None):
    now=now or datetime.now(CN);today=pd.Timestamp(now.date())
    if not is_session(today):return False
    expected=previous_session(today)if now.hour*60+now.minute<15*60+15 else today
    d=read(OUT/'daily_status.json')
    if d.get('status')not in ('OK','OK_PAPER_ONLY')or d.get('asof')!=str(expected.date()):return True
    try:
        dates=pd.read_csv(OUT/'latest_ranking.csv',usecols=['date']).date
        return len(dates)==0 or dates.nunique()!=1 or str(pd.Timestamp(dates.iloc[0]).date())!=str(expected.date())
    except Exception:return True
