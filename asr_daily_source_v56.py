"""Date-bound daily capture for the frozen cohort; no signal backfill or budget reset."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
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

from asr_forward_v53 import (ROOT, LOCAL, sha, write_json, current_session,
    check_quote_clock, feature_row, score_same_input)
from asr_forward_baostock_v54 import query, normalize_bs_pair, readiness
from asr_source_guard_v54 import GuardedHTTP, balanced_symbols

PROFILE='research/asr_v56_daily_profile.json'
PHASE='v56-date-bound-serialized-baostock-fixed-cohort-capture'


def now():return datetime.now(timezone.utc)
def load(path):return json.loads(Path(path).read_text())


def committed(path, commit='HEAD'):
    name=str(Path(path).relative_to(ROOT))
    if Path(path).read_bytes()!=subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT):
        raise ValueError('Evidence must already be committed: '+name)


def load_profile():
    path=ROOT/PROFILE;profile=load(path)
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',PROFILE],cwd=ROOT).decode().strip()
    committed(path,commit)
    for name,digest in profile['frozen_sha256'].items():
        if sha(ROOT/name)!=digest:raise ValueError('Changed daily profile input: '+name)
        if not name.startswith('data_research/'):committed(ROOT/name,commit)
    for package,expected in profile['runtime'].items():
        if version(package)!=expected:raise ValueError('Runtime mismatch: '+package)
    return profile,commit


def daily_state(day, profile, clock):
    """Read all registered source attempts across versions before reserving another."""
    captures=[];unfinished=[]
    for parent in profile['budget_roots']:
        directory=ROOT/parent/day
        for run in sorted(directory.glob('*')):
            if not run.is_dir():continue
            path=run/'capture.json'
            if not path.exists():unfinished.append(str(run.relative_to(ROOT)));continue
            payload=load(path)
            if payload['signal_date']!=day:raise ValueError('Wrong date in prior capture')
            if payload.get('full_pool_capture_complete') and payload.get('rankings_generated'):
                raise FileExistsError('A complete signal already exists for this date')
            finished=datetime.fromisoformat(payload['finished_at'])
            if finished.tzinfo is None or finished>clock+timedelta(seconds=5):raise ValueError('Invalid prior completion clock')
            captures.append((path,finished))
        if (directory/'complete_signal.json').exists():raise FileExistsError('Completed-date marker exists')
    latest=max((stamp for _,stamp in captures),default=None)
    remaining=max(0,profile['max_runs_per_date']-len(captures))
    earliest=latest+timedelta(seconds=profile['minimum_recheck_seconds']) if latest else None
    return dict(signal_date=day,attempts_used=len(captures),attempts_remaining=remaining,
        unfinished_runs=unfinished,earliest_next_run_at=earliest.isoformat() if earliest else None,
        ready=not unfinished and remaining>0 and (earliest is None or clock>=earliest),
        captures=[str(path.relative_to(ROOT)) for path,_ in captures])


def require_budget(day,profile,clock):
    state=daily_state(day,profile,clock)
    if state['unfinished_runs']:raise ValueError('Unfinished prior run; inspect its actual process before proceeding')
    if state['attempts_remaining']==0:raise ValueError('Shared daily source budget exhausted; changing contracts cannot reset it')
    if not state['ready']:raise ValueError('Source recheck too early')
    return state


def prepare(day):
    current_session(day,now());profile,commit=load_profile()
    require_budget(day,profile,now())
    target=ROOT/'research/asr_daily_contracts'/day/'baostock_v56.json'
    contract=dict(profile,phase=PHASE,signal_date=day,prepared_at=now().isoformat(),
        profile_file=PROFILE,profile_sha256=sha(ROOT/PROFILE),profile_registration_commit=commit,
        full_current_exchange_universe=False,universe_scope='FIXED_2026_11_13_REQUESTED_COHORT',
        source_implementation='asr_daily_source_v56.py')
    target.parent.mkdir(parents=True,exist_ok=True);write_json(target,contract)
    return target


def load_contract(path):
    path=ROOT/path;contract=load(path);day=contract['signal_date']
    current_session(day,now());profile,commit=load_profile()
    expected=ROOT/'research/asr_daily_contracts'/day/'baostock_v56.json'
    if path.resolve()!=expected.resolve():raise ValueError('Noncanonical daily contract path')
    committed(path)
    if contract['profile_sha256']!=sha(ROOT/PROFILE) or contract['profile_registration_commit']!=commit:
        raise ValueError('Different daily profile registration')
    if any(contract.get(k)!=v for k,v in profile.items() if k!='phase'):
        raise ValueError('Daily contract changed frozen profile rules')
    if contract['phase']!=PHASE or contract['source_implementation']!='asr_daily_source_v56.py':
        raise ValueError('Different daily source implementation')
    prepared=datetime.fromisoformat(contract['prepared_at'])
    if prepared.tzinfo is None or prepared>now() or prepared.astimezone(LOCAL).date().isoformat()!=day:
        raise ValueError('Daily contract must be prepared on its signal date')
    current_session(day,prepared)
    return contract


@contextmanager
def day_lock(day):
    directory=ROOT/'data_research/asr_daily_v56/locks';directory.mkdir(parents=True,exist_ok=True)
    with (directory/(day+'.lock')).open('a+') as handle:
        try:fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Another source capture holds the daily process lock') from None
        try:yield
        finally:fcntl.flock(handle,fcntl.LOCK_UN)


class SerialHistory:
    def __init__(self,bs,contract):
        self.bs=bs;self.contract=contract;self.calls=0;self.last_finished=None

    def fetch(self,symbol,flag,path):
        if self.last_finished is not None:
            delay=self.contract['minimum_query_gap_seconds']-(time.monotonic()-self.last_finished)
            if delay>0:time.sleep(delay)
        self.calls+=1
        try:return query(self.bs,symbol,flag,self.contract['history_start'],self.contract['signal_date'],path)
        finally:self.last_finished=time.monotonic()


def collect_symbol(symbol,history,data,day):
    directory=data/symbol;directory.mkdir()
    result=dict(symbol=symbol,attempted=True,ok=False,eligible=False);values=None
    try:
        raw=history.fetch(symbol,'3',directory/'raw.json')
        hfq=history.fetch(symbol,'1',directory/'hfq.json')
        bars=normalize_bs_pair(raw,hfq,day);target=directory/'bars.parquet';bars.to_parquet(target,index=False)
        values,reason=feature_row(bars,day)
        if bars.isST.iloc[-1]=='1':values,reason=None,'CURRENT_SOURCE_ST'
        elif bars.tradestatus.iloc[-1]=='0':values,reason=None,'CURRENT_SOURCE_SUSPENDED'
        result.update(ok=True,eligible=values is not None,reason=reason,rows=len(bars),last_date=bars.date.iloc[-1],
            bars_file=str(target.relative_to(ROOT)),bars_sha256=sha(target))
        if values is not None:
            values['symbol'],values['date']=symbol,day
            values['turnover20']=float(bars.amount.tail(20).mean())
    except Exception as exc:
        result.update(reason='SOURCE_OR_SCHEMA_FAILURE',error=type(exc).__name__+': '+str(exc)[:600])
    write_json(directory/'outcome.json',result)
    return result,values


def capture_locked(path,contract):
    import baostock as bs
    day=contract['signal_date'];current_session(day,now())
    state=require_budget(day,contract,now())
    universe=load(ROOT/contract['universe']);order=balanced_symbols([r for r in universe if r['reason'] is None])
    if len(order)!=contract['expected_requested']:raise ValueError('Frozen cohort size changed')
    if not set(contract['pilot_symbols']).issubset(order):raise ValueError('Pilot absent from frozen cohort')
    stamp=now().strftime('%Y%m%dT%H%M%S%fZ')
    data=ROOT/'data_research/asr_daily_v56'/day/stamp
    pub=ROOT/'reports_v3/asr_daily_v56'/day/stamp
    data.mkdir(parents=True,exist_ok=False);pub.mkdir(parents=True,exist_ok=False)
    write_json(pub/'universe.json',universe);write_json(pub/'request_order.json',order)
    source_commit=subprocess.check_output(['git','log','-1','--format=%H','--',str(path.relative_to(ROOT))],cwd=ROOT).decode().strip()
    result=dict(phase=PHASE,signal_date=day,run_id=stamp,registration_commit=source_commit,
        source_spec=str(path.relative_to(ROOT)),spec_sha256=sha(path),started_at=now().isoformat(),
        status='PAPER_ONLY_BLOCKED',requested=len(order),prior_source_runs=state['attempts_used'],
        universe_scope=contract['universe_scope'],full_current_exchange_universe=False,
        preflight_ready=False,full_pool_capture_complete=False,rankings_generated=False,
        new_market_replay=False,model_retrained=False,parameter_search=False,future_returns_observed=False,
        strict_pit_qualified=False,actual_broker_reconciled=False,historical_accounts_modified=False,
        qualified_win_rate=None,whole_history_net_metrics=None,
        source_change='Baostock hfq flag1 OHLC, raw flag3 CNY amount and shares/100 hands; current flags observed')
    history=SerialHistory(bs,contract);records={};features={};logged_in=False
    try:
        client=GuardedHTTP(data/'http',blocked_hosts=contract['blocked_http_hosts'])
        response=client.get('https://qt.gtimg.cn/q=sh000300,sz000001')
        clocks={symbol:body.split('~')[30] for symbol,body in re.findall(r'v_(\w+)="([^"]*)"',response.content.decode('gbk')) if len(body.split('~'))>30}
        check_quote_clock(clocks,day,now());result['provider_clocks']=clocks
        socket.setdefaulttimeout(20)
        login=bs.login();result['login']=dict(code=login.error_code,message=login.error_msg)
        if login.error_code!='0':raise ValueError('Baostock login failed')
        logged_in=True
        benchmark=history.fetch('sh000300','3',data/'benchmark.json')
        result['benchmark_last_date']=benchmark.date.iloc[-1]

        def collect(symbol):
            row,values=collect_symbol(symbol,history,data,day);records[symbol]=row
            if values is not None:features[symbol]=values
            return row

        pilots=[]
        if result['benchmark_last_date']==day:
            for symbol in contract['pilot_symbols']:pilots.append(collect(symbol))
        result['preflight_ready']=readiness(day,result['benchmark_last_date'],pilots)
        if not result['preflight_ready']:
            result['failure']='SOURCE_CLOCK_OR_PILOT_NOT_READY; full collection and scoring not started'
        else:
            failures=0
            for index,symbol in enumerate(order,1):
                if symbol in records:continue
                if failures>=contract['consecutive_failure_stop']:break
                row=collect(symbol);failures=0 if row['ok'] else failures+1
                if index%100==0:print('COLLECT',index,'/',len(order),flush=True)
            result['full_pool_capture_complete']=len(records)==len(order) and all(r['ok'] for r in records.values())
            if result['full_pool_capture_complete']:
                current_session(day,now())
                if not features:raise ValueError('No eligible common features')
                bundles={name:joblib.load(ROOT/row['file']) for name,row in contract['models'].items()}
                if any(bundle['fold']['test_end']>=day for bundle in bundles.values()):raise ValueError('Signal overlaps the frozen test window')
                matrix=pd.concat(features.values(),ignore_index=True).sort_values('symbol').reset_index(drop=True)
                matrix.to_parquet(data/'features.parquet',index=False)
                rankings=score_same_input(matrix,bundles)
                common=dict(file=str((data/'features.parquet').relative_to(ROOT)),sha256=sha(data/'features.parquet'),
                    candidates=len(matrix),symbol_sha256=hashlib.sha256(('\n'.join(matrix.symbol)+'\n').encode()).hexdigest())
                result['common_input']=common;result['rankings']={}
                for name,frame in rankings.items():
                    target=pub/(name+'_ranking.csv');frame.to_csv(target,index=False)
                    frame.head(contract['top_k']).to_csv(pub/(name+'_top20.csv'),index=False)
                    result['rankings'][name]=dict(file=str(target.relative_to(ROOT)),sha256=sha(target),candidates=len(frame),
                        common_input_sha256=common['sha256'],model_sha256=sha(ROOT/contract['models'][name]['file']))
                current_session(day,now())
                result.update(rankings_generated=True,generated_at=now().isoformat())
            else:result['failure']='Incomplete fixed-cohort collection; no new rankings'
    except Exception as exc:
        result['failure']=type(exc).__name__+': '+str(exc)[:800]
    finally:
        if logged_in:
            try:bs.logout()
            except Exception as exc:result['logout_error']=type(exc).__name__+': '+str(exc)[:300]
        outcomes=[records.get(symbol,dict(symbol=symbol,attempted=False,ok=False,eligible=False,
            reason='NOT_ATTEMPTED_PREFLIGHT_OR_CIRCUIT_STOP')) for symbol in order]
        write_json(pub/'outcomes.json',outcomes)
        result.update(query_calls=history.calls,attempted_symbols=len(records),source_success=sum(r['ok'] for r in records.values()),
            source_failed=sum(not r['ok'] for r in records.values()),feature_eligible=len(features),
            unattempted_symbols=len(order)-len(records),finished_at=now().isoformat())
        files=sorted(p for p in data.rglob('*') if p.is_file())+sorted(p for p in pub.rglob('*') if p.is_file())
        result['evidence_sha256']={str(p.relative_to(ROOT)):sha(p) for p in files}
        write_json(pub/'capture.json',result)
        if result['full_pool_capture_complete'] and result['rankings_generated']:
            write_json(pub.parent/'complete_signal.json',dict(run_id=stamp,capture_sha256=sha(pub/'capture.json')))
    print(json.dumps({k:v for k,v in result.items() if k not in ['evidence_sha256','rankings']},ensure_ascii=False,indent=2),flush=True)
    return result


def capture(path):
    path=ROOT/path;contract=load_contract(path)
    with day_lock(contract['signal_date']):return capture_locked(path,contract)


if __name__=='__main__':
    parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='action',required=True)
    for action in ['prepare','status']:
        command=sub.add_parser(action);command.add_argument('--date',default=datetime.now(LOCAL).date().isoformat())
    command=sub.add_parser('capture');command.add_argument('--contract',required=True)
    args=parser.parse_args()
    if args.action=='prepare':print(prepare(args.date))
    elif args.action=='status':
        profile,_=load_profile();print(json.dumps(daily_state(args.date,profile,now()),ensure_ascii=False,indent=2))
    else:raise SystemExit(0 if capture(args.contract)['rankings_generated'] else 2)
