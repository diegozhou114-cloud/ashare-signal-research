"""Serialized, bounded historical-membership collection; no empty-as-coverage."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

import pandas as pd

from asr_reference_ingest import ROOT,dump,sha


def worker(kind,date,path):
    import baostock as bs
    socket.setdefaulttimeout(20)
    login=bs.login()
    if login.error_code!='0':raise ValueError('Login failed: '+login.error_msg)
    result=bs.query_stock_basic() if kind=='basic' else bs.query_all_stock(day=date)
    rows=[]
    while result.next():rows.append(result.get_row_data())
    dump(path,dict(kind=kind,date=date,observed_at=datetime.now(timezone.utc).isoformat(),
         fields=result.fields,rows=rows,error_code=result.error_code,error_msg=result.error_msg))
    bs.logout()
    if result.error_code!='0' or not rows:raise ValueError('Provider error/empty response is not coverage')


def run():
    spec=ROOT/'research/asr_v7_lifecycle_settlement.json'
    original=ROOT/'data_research/time_extension_v4'
    old=json.loads((original/'manifest.json').read_text())
    benchmark=original/'bars/sh000300.csv'
    if sha(benchmark)!=old['files'][benchmark.name]:raise ValueError('Mutated benchmark')
    b=pd.read_csv(benchmark,parse_dates=['date'])
    dates=[str(g.date.max().date()) for _,g in b[b.date.ge('2013-01-01')].groupby(b.date.dt.year)]
    out=ROOT/'data_research/asr_v7/lifecycle';out.mkdir(parents=True,exist_ok=False)
    manifest=dict(spec_sha256=sha(spec),source_sha256=sha(Path(__file__)),benchmark_sha256=sha(benchmark),results=[],complete=False)
    for kind,date in [('basic',None)]+[('membership',d) for d in dates]:
        attempts=[];ok=False
        for attempt in [1,2]:
            target=out/(kind+('_'+date if date else '')+f'__attempt{attempt}.json')
            log=target.with_suffix('.log')
            try:
                cmd=[sys.executable,str(Path(__file__).resolve()),'--worker',kind,'--output',str(target)]
                if date:cmd+=['--date',date]
                r=subprocess.run(cmd,capture_output=True,text=True,timeout=45)
                log.write_text(r.stdout+'\n'+r.stderr)
                if r.returncode:raise ValueError(r.stderr[-700:])
                value=json.loads(target.read_text())
                if not value['rows'] or value['error_code']!='0':raise ValueError('Invalid result')
                attempts.append(dict(file=target.name,sha256=sha(target),log_sha256=sha(log),ok=True));ok=True
                break
            except (ValueError,OSError,subprocess.TimeoutExpired) as exc:
                if not log.exists():log.write_text(str(exc))
                item=dict(ok=False,error=str(exc)[:800],log_sha256=sha(log))
                if target.exists():item.update(file=target.name,sha256=sha(target))
                attempts.append(item)
                time.sleep(1)
        record=dict(kind=kind,date=date,ok=ok,attempts=attempts)
        if ok:record.update(file=target.name,sha256=sha(target),rows=len(value['rows']))
        manifest['results'].append(record);dump(out/'manifest.json',manifest)
        print('LIFECYCLE',kind,date,ok,record.get('rows'),flush=True)
        time.sleep(1)
    manifest['complete']=True;dump(out/'manifest.json',manifest)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--worker',choices=['basic','membership']);p.add_argument('--date');p.add_argument('--output')
    a=p.parse_args();worker(a.worker,a.date,a.output) if a.worker else run()
