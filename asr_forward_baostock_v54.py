"""Serialized, clock-gated free-source capture; no retries of the blocked HTTP host."""
from datetime import datetime,timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import socket
import subprocess
import time

import joblib
import pandas as pd

from asr_forward_v53 import (ROOT,sha,write_json,current_session,check_quote_clock,
                            normalize_pair,feature_row,score_same_input)
from asr_source_guard_v54 import GuardedHTTP,balanced_symbols

SPEC=ROOT/'research/asr_v54_source_capture.json'
FIELDS='date,code,open,high,low,close,volume,amount,tradestatus,isST'


def query(bs,symbol,flag,start,end,path):
    started=datetime.now(timezone.utc).isoformat()
    payload=dict(symbol=symbol,adjustflag=flag,query_start=start,query_end=end,
        started_at=started,fields=[],rows=[])
    try:
        result=bs.query_history_k_data_plus(symbol[:2]+'.'+symbol[2:],FIELDS,
            start_date=start,end_date=end,frequency='d',adjustflag=flag)
        payload.update(error_code=result.error_code,error_message=result.error_msg,fields=result.fields)
        rows=payload['rows']
        while result.next():rows.append(result.get_row_data())
    except Exception as exc:
        payload['error']=type(exc).__name__+': '+str(exc)[:500]
        raise
    finally:
        payload['finished_at']=datetime.now(timezone.utc).isoformat()
        write_json(path,payload)
    if result.error_code!='0' or not rows:raise ValueError('Provider error or empty rows; see '+str(path))
    if result.fields!=FIELDS.split(','):raise ValueError('Unexpected Baostock fields')
    frame=pd.DataFrame(rows,columns=result.fields)
    if not frame.code.eq(symbol[:2]+'.'+symbol[2:]).all():raise ValueError('Identity mismatch')
    return frame


def normalize_bs_pair(raw,hfq,day):
    mapping={'date':'日期','open':'开盘','close':'收盘','high':'最高','low':'最低','volume':'成交量','amount':'成交额'}
    frames=[]
    for source in [raw,hfq]:
        frame=source.rename(columns=mapping).copy()
        frame['成交量']=pd.to_numeric(frame['成交量'],errors='raise')/100  # source shares -> model hands
        frames.append(frame)
    b=normalize_pair(*frames,day)
    if not raw.tradestatus.isin(['0','1']).all() or not raw.isST.isin(['0','1']).all():
        raise ValueError('Unknown trading/risk flags')
    b['tradestatus']=raw.tradestatus.to_numpy()
    b['isST']=raw.isST.to_numpy()
    return b


def readiness(day,benchmark_last,pilot_rows):
    return benchmark_last==day and len(pilot_rows)==4 and all(
        r['ok'] and r.get('last_date')==day for r in pilot_rows)


def run():
    import baostock as bs
    spec=json.loads(SPEC.read_text());day=spec['signal_date']
    current_session(day,datetime.now(timezone.utc))
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',str(SPEC.relative_to(ROOT))],cwd=ROOT).decode().strip()
    assert SPEC.read_bytes()==subprocess.check_output(['git','show',commit+':'+str(SPEC.relative_to(ROOT))],cwd=ROOT)
    for name,digest in spec['frozen_sha256'].items():
        assert sha(ROOT/name)==digest,name
        if not name.startswith('data_research/'):
            assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    for package,expected in spec['runtime'].items():assert version(package)==expected,package
    parent=ROOT/'reports_v3/asr_v54'/day
    previous=sorted(parent.glob('*/capture.json'))
    if any(not (p/'capture.json').exists() for p in parent.glob('*') if p.is_dir()):
        raise ValueError('Unfinished prior run; inspect its live process before any new attempt')
    if (parent/'complete_signal.json').exists():raise FileExistsError('Completed signal already exists for date')
    if len(previous)>=spec['max_runs_per_date']:raise ValueError('Preregistered daily attempt budget exhausted')
    if previous:
        latest=max(datetime.fromisoformat(json.loads(p.read_text())['finished_at']) for p in previous)
        if (datetime.now(timezone.utc)-latest).total_seconds()<spec['minimum_recheck_seconds']:
            raise ValueError('Source recheck too early; no network request made')
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    data=ROOT/'data_research/asr_v54'/day/run_id;pub=parent/run_id
    data.mkdir(parents=True,exist_ok=False);pub.mkdir(parents=True,exist_ok=False)
    result=dict(phase='v54-serialized-baostock-clock-gated-capture',signal_date=day,run_id=run_id,
        registration_commit=commit,spec_sha256=sha(SPEC),started_at=datetime.now(timezone.utc).isoformat(),
        status='PAPER_ONLY_BLOCKED',preflight_ready=False,full_pool_capture_complete=False,
        rankings_generated=False,new_market_replay=False,model_retrained=False,parameter_search=False,
        future_returns_observed=False,qualified_win_rate=None,whole_history_net_metrics=None,
        source_change='Baostock hfq flag1 OHLC, raw flag3 actual amount and volume shares/100; current flags observed',
        strict_pit_qualified=False,actual_broker_reconciled=False,historical_accounts_modified=False)
    universe=json.loads((ROOT/spec['universe']).read_text())
    candidates=[r for r in universe if r['reason'] is None]
    order=balanced_symbols(candidates)
    result['requested']=len(order)
    write_json(pub/'universe.json',universe);write_json(pub/'request_order.json',order)
    records={};frames={};queries=0;logged_in=False
    try:
        client=GuardedHTTP(data/'http',blocked_hosts=spec['blocked_http_hosts'])
        response=client.get('https://qt.gtimg.cn/q=sh000300,sz000001')
        clocks={s:body.split('~')[30] for s,body in re.findall(r'v_(\w+)="([^"]*)"',response.content.decode('gbk')) if len(body.split('~'))>30}
        check_quote_clock(clocks,day,datetime.now(timezone.utc));result['provider_clocks']=clocks
        socket.setdefaulttimeout(20)
        login=bs.login();result['login']=dict(code=login.error_code,message=login.error_msg)
        if login.error_code!='0':raise ValueError('Baostock login failed')
        logged_in=True
        benchmark_path=data/'benchmark.json';queries+=1
        benchmark=query(bs,'sh000300','3',spec['history_start'],day,benchmark_path)
        result['benchmark_last_date']=benchmark.date.iloc[-1]

        def collect(symbol):
            nonlocal queries
            directory=data/symbol;directory.mkdir()
            record=dict(symbol=symbol,attempted=True,ok=False,eligible=False)
            try:
                queries+=1;raw=query(bs,symbol,'3',spec['history_start'],day,directory/'raw.json')
                time.sleep(spec['minimum_query_gap_seconds'])
                queries+=1;hfq=query(bs,symbol,'1',spec['history_start'],day,directory/'hfq.json')
                b=normalize_bs_pair(raw,hfq,day)
                path=directory/'bars.parquet';b.to_parquet(path,index=False)
                values,reason=feature_row(b,day)
                if b.isST.iloc[-1]=='1':values,reason=None,'CURRENT_SOURCE_ST'
                elif b.tradestatus.iloc[-1]=='0':values,reason=None,'CURRENT_SOURCE_SUSPENDED'
                record.update(ok=True,eligible=values is not None,reason=reason,rows=len(b),last_date=b.date.iloc[-1],
                              bars_file=str(path.relative_to(ROOT)),bars_sha256=sha(path))
                if values is not None:
                    values['date'],values['symbol'],values['turnover20']=day,symbol,float(b.amount.tail(20).mean())
                    frames[symbol]=values
            except Exception as exc:
                record.update(reason='SOURCE_OR_SCHEMA_FAILURE',error=type(exc).__name__+': '+str(exc)[:600])
            records[symbol]=record
            write_json(directory/'outcome.json',record)
            return record

        # Pilots are preregistered, paired across exchanges and never selected by score.
        pilots=[]
        if result['benchmark_last_date']==day:
            for symbol in spec['pilot_symbols']:
                pilots.append(collect(symbol));time.sleep(spec['minimum_query_gap_seconds'])
        result['preflight_ready']=readiness(day,result['benchmark_last_date'],pilots)
        if not result['preflight_ready']:
            result['failure']='SOURCE_CLOCK_OR_PILOT_NOT_READY; full collection and scoring not started'
        else:
            consecutive_failures=0
            for index,symbol in enumerate(order,1):
                if symbol in records:continue
                if consecutive_failures>=spec['consecutive_failure_stop']:break
                row=collect(symbol);consecutive_failures=0 if row['ok'] else consecutive_failures+1
                if index%100==0:print('COLLECT',index,'/',len(order),flush=True)
                time.sleep(spec['minimum_query_gap_seconds'])
            result['full_pool_capture_complete']=len(records)==len(order) and all(r['ok'] for r in records.values())
            if result['full_pool_capture_complete']:
                current_session(day,datetime.now(timezone.utc))
                if not frames:raise ValueError('No common eligible features')
                x=pd.concat(frames.values(),ignore_index=True).sort_values('symbol').reset_index(drop=True)
                x.to_parquet(data/'features.parquet',index=False)
                common=dict(file=str((data/'features.parquet').relative_to(ROOT)),sha256=sha(data/'features.parquet'),candidates=len(x))
                result['common_input']=common;result['rankings']={}
                bundles={name:joblib.load(ROOT/model['file']) for name,model in spec['models'].items()}
                for name,ranking in score_same_input(x,bundles).items():
                    path=pub/(name+'_ranking.csv');ranking.to_csv(path,index=False)
                    ranking.head(20).to_csv(pub/(name+'_top20.csv'),index=False)
                    result['rankings'][name]=dict(file=str(path.relative_to(ROOT)),sha256=sha(path),common_input_sha256=common['sha256'])
                result['rankings_generated']=True
            else:result['failure']='Incomplete full collection; no new rankings'
    except Exception as exc:
        result['failure']=type(exc).__name__+': '+str(exc)[:800]
    finally:
        if logged_in:bs.logout()
        outcomes=[records.get(symbol,dict(symbol=symbol,attempted=False,ok=False,eligible=False,
            reason='NOT_ATTEMPTED_PREFLIGHT_OR_CIRCUIT_STOP')) for symbol in order]
        write_json(pub/'outcomes.json',outcomes)
        result.update(query_calls=queries,attempted_symbols=len(records),source_success=sum(r['ok'] for r in records.values()),
            feature_eligible=sum(r['eligible'] for r in records.values()),unattempted_symbols=len(order)-len(records),
            finished_at=datetime.now(timezone.utc).isoformat())
        files=sorted(p for p in data.rglob('*') if p.is_file())+sorted(p for p in pub.rglob('*') if p.is_file())
        result['evidence_sha256']={str(p.relative_to(ROOT)):sha(p) for p in files}
        write_json(pub/'capture.json',result)
        if result['full_pool_capture_complete'] and result['rankings_generated']:
            write_json(parent/'complete_signal.json',dict(run_id=run_id,capture_sha256=sha(pub/'capture.json')))
    print(json.dumps({k:v for k,v in result.items() if k!='evidence_sha256'},ensure_ascii=False,indent=2),flush=True)
    return result


if __name__=='__main__':run()
