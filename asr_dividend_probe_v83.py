"""Bounded AKShare dividend-source evidence for four factor-debugging cases."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

from asr_current_context_v80 import ContextHTTP
from asr_akshare_router_v79 import bounded_wait
from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_forward_akshare_v80 import checked, committed, read

PROVIDERS = {'eastmoney':('datacenter-web.eastmoney.com',2,20),
             'ths':('basic.10jqka.com.cn',1,15)}


def classify_table(frame,provider,target_date):
    column = '除权除息日' if provider == 'eastmoney' else 'A股除权除息日'
    if frame.empty or column not in frame:
        raise ValueError('No usable A-share dividend table')
    dates = pd.to_datetime(frame[column],errors='coerce').dt.strftime('%Y-%m-%d')
    matched = frame.loc[dates.eq(target_date)].copy()
    return dict(table_rows=len(frame),columns=[str(c) for c in frame.columns],
                matching_ex_date_rows=len(matched),not_found_is_not_no_event=True),matched


def worker(request_file):
    request = read(request_file);directory = ROOT / request['directory']
    provider,symbol = request['provider'],request['symbol']
    host,maximum,_ = PROVIDERS[provider]
    result = dict(provider=provider,symbol=symbol,target_date=request['target_date'],ok=False,
                  started_at=datetime.now(timezone.utc).isoformat())
    try:
        import akshare as ak
        with ContextHTTP(directory / 'http',host,maximum):
            frame = (ak.stock_fhps_detail_em(symbol=symbol[2:]) if provider == 'eastmoney'
                     else ak.stock_fhps_detail_ths(symbol=symbol[2:]))
        frame.to_csv(directory / 'sdk_table.csv',index=False)
        classification,matched = classify_table(frame,provider,request['target_date'])
        matched.to_csv(directory / 'matching_rows.csv',index=False)
        result.update(ok=True,**classification,table=str((directory / 'sdk_table.csv').relative_to(ROOT)),
                      table_sha256=sha(directory / 'sdk_table.csv'),matches=str((directory / 'matching_rows.csv').relative_to(ROOT)),
                      matches_sha256=sha(directory / 'matching_rows.csv'))
    except Exception as error:
        result.update(error_type=type(error).__name__,error=str(error)[:1000])
    result['finished_at'] = datetime.now(timezone.utc).isoformat()
    write_json(directory / 'result.json',result)


def source_attempt(directory,provider,symbol,target_date):
    directory.mkdir(parents=True,exist_ok=False)
    request = dict(directory=str(directory.relative_to(ROOT)),provider=provider,symbol=symbol,target_date=target_date)
    request_file = directory / 'worker_request.json';write_json(request_file,request)
    with (directory / 'worker.log').open('x') as log:
        child = subprocess.Popen([sys.executable,str(Path(__file__).resolve()),'--worker',str(request_file.relative_to(ROOT))],cwd=ROOT,stdout=log,stderr=log)
        completed = bounded_wait(child,PROVIDERS[provider][2])
    if not completed:
        result = dict(provider=provider,symbol=symbol,target_date=target_date,ok=False,error_type='HARD_DEADLINE',child_reaped=True)
        write_json(directory / 'deadline.json',result)
        return result
    path = directory / 'result.json'
    if child.returncode or not path.exists():
        return dict(provider=provider,symbol=symbol,target_date=target_date,ok=False,error_type='WORKER_EXIT')
    return read(path)


def collect_cases(cases,directory,attempt=source_attempt):
    unavailable,results = {},[]
    for case in cases:
        attempts,selected = [],None
        for provider in PROVIDERS:
            if provider in unavailable:
                attempts.append(dict(provider=provider,skipped=True,reason=unavailable[provider]));continue
            target = directory / case['symbol'] / provider
            result = attempt(target,provider,case['symbol'],case['target_date'])
            attempts.append(result)
            if result['ok']:
                selected = provider;break
            receipts = [read(p) for p in target.glob('http/*/receipt.json')]
            if (result.get('error_type') in ['HARD_DEADLINE','Timeout','ReadTimeout','ConnectTimeout','ConnectionError','SSLError']
                or any('ACCESS_RESTRICTED' in r.get('error','') for r in receipts)):
                unavailable[provider] = result.get('error_type','SOURCE_UNAVAILABLE')
        results.append(dict(**case,selected_provider=selected,attempts=attempts,
            source_available=selected is not None,primary_issuer_terms_verified=False,account_settlement_ready=False))
    return results


def run(protocol):
    committed(ROOT / protocol);spec = read(protocol)
    for path,digest in spec['frozen_sha256'].items():checked(path,digest)
    directory,public = ROOT / spec['data_directory'],ROOT / spec['report_directory']
    if directory.exists() or public.exists():raise FileExistsError('Dividend probe already reserved')
    directory.mkdir(parents=True);public.mkdir(parents=True)
    cases = collect_cases(spec['cases'],directory)
    count = len(list(directory.rglob('http/*/request.json')))
    if count > spec['maximum_http_requests']:raise ValueError('Source probe request cap exceeded')
    output = dict(phase='v83-public-dividend-source-debugging-probe',finished_at=datetime.now(timezone.utc).isoformat(),
        protocol=protocol,protocol_sha256=sha(ROOT / protocol),cases=cases,actual_http_requests=count,
        evidence_sha256={str(p.relative_to(ROOT)):sha(p) for p in directory.rglob('*') if p.is_file()},
        primary_issuer_terms_verified=False,independent_factor_fallback_qualified=False,model_changed=False,
        new_training_runs=0,new_account_replays=0,new_signal_days=0,qualified_win_rate=None)
    write_json(public / 'summary.json',output)
    return public / 'summary.json'


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':worker(sys.argv[2])
    else:
        parser = argparse.ArgumentParser(description=__doc__);parser.add_argument('protocol')
        print(str(run(parser.parse_args().protocol).relative_to(ROOT)))
