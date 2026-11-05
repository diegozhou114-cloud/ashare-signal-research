"""Bounded free-source collection; keep provider rows, HTTP receipts and failures."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

import pandas as pd

ROOT = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def dump(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    tmp.replace(path)


def worker(source, symbol, output, start, end):
    """Isolated clients: Baostock's connection is not thread safe."""
    path = Path(output)
    observed = datetime.now(timezone.utc).isoformat()
    args = dict(symbol=symbol,start=start,end=end)
    if source == 'st':
        import baostock as bs
        import socket
        socket.setdefaulttimeout(15)
        login = bs.login()
        if login.error_code != '0':
            raise ValueError('Baostock login: '+login.error_msg)
        fields = 'date,code,open,close,volume,tradestatus,isST'
        query = bs.query_history_k_data_plus(symbol[:2]+'.'+symbol[2:],fields,
                    start_date=start,end_date=end,frequency='d',adjustflag='3')
        rows = []
        while query.next():
            rows.append(query.get_row_data())
        result = dict(source='baostock_raw_daily',observed_at=observed,query=args,
                      fields=query.fields,rows=rows,error_code=query.error_code,error_msg=query.error_msg)
        bs.logout()
        dump(path,result)
        if result['error_code'] != '0':
            raise ValueError('Baostock result: '+result['error_msg'])
    else:
        import requests
        import akshare as ak
        receipts = []
        original = requests.sessions.Session.request

        def record(session, method, url, **kwargs):
            kwargs['timeout'] = (5,15)
            response = original(session,method,url,**kwargs)
            raw = path.with_name(path.stem+f'__http{len(receipts)}.bin')
            raw.write_bytes(response.content)
            receipts.append(dict(method=method,url=response.url,status=response.status_code,
                                 file=raw.name,sha256=sha(raw)))
            return response

        requests.sessions.Session.request = record
        try:
            frame = ak.stock_dividend_cninfo(symbol=symbol[2:])
        finally:
            dump(path.with_name(path.stem+'__http.json'),receipts)
        result = dict(source='akshare_cninfo_dividends',observed_at=observed,query=args,
                      rows=json.loads(frame.to_json(orient='records',force_ascii=False,date_format='iso')),
                      http_receipts=receipts)
        dump(path,result)


def collect_one(job):
    source,symbol,out,start,end,attempts,timeout = job
    receipt = out/source/(symbol+'.json')
    status = out/source/(symbol+'__status.json')
    if status.exists():
        saved = json.loads(status.read_text())
        if saved.get('ok') and receipt.exists() and sha(receipt)==saved.get('sha256'):
            x = json.loads(receipt.read_text())
            if x['query']==dict(symbol=symbol,start=start,end=end):
                for item in x.get('http_receipts',[]):
                    if sha(receipt.parent/item['file'])!=item['sha256']:
                        raise ValueError('Mutated HTTP receipt: '+item['file'])
                return saved
    call_id=uuid.uuid4().hex
    # Canonical success/status files are pointers for convenience; keep every
    # attempt and previous pointer immutable across retries and resumed calls.
    for previous in [receipt,status]:
        if previous.exists():
            previous.with_name(symbol+'__call'+call_id+'__previous_'+previous.name).write_bytes(previous.read_bytes())
    errors,attempt_files = [],[]
    for attempt in range(1,attempts+1):
        target = receipt.with_name(symbol+'__call'+call_id+f'__attempt{attempt}.json')
        log = target.with_suffix('.log')
        try:
            r = subprocess.run([sys.executable,str(Path(__file__).resolve()),'--worker',source,
                                '--symbol',symbol,'--output',str(target),'--start',start,'--end',end],
                               capture_output=True,text=True,timeout=timeout)
            log.write_text(r.stdout+'\n'+r.stderr)
            if r.returncode:
                raise ValueError(r.stderr[-500:] or r.stdout[-500:])
            x = json.loads(target.read_text())
            if not x['rows']:
                raise ValueError('EMPTY_RESPONSE_IS_NOT_COVERAGE')
            receipt.write_bytes(target.read_bytes())
            attempt_files.append(dict(attempt=attempt,file=target.name,sha256=sha(target),log_sha256=sha(log)))
            saved = dict(source=source,symbol=symbol,ok=True,rows=len(x['rows']),
                         sha256=sha(receipt),attempt=attempt,errors=errors,call_id=call_id,attempt_files=attempt_files)
            dump(status,saved)
            return saved
        except (subprocess.TimeoutExpired,ValueError,OSError) as exc:
            errors.append(dict(attempt=attempt,error=type(exc).__name__+': '+str(exc)[:600]))
            if not log.exists():log.write_text(errors[-1]['error'])
            evidence=dict(attempt=attempt,log_file=log.name,log_sha256=sha(log))
            if target.exists():evidence.update(file=target.name,sha256=sha(target))
            attempt_files.append(evidence)
            if attempt<attempts:
                time.sleep(1)
    saved = dict(source=source,symbol=symbol,ok=False,rows=0,errors=errors,call_id=call_id,attempt_files=attempt_files)
    dump(status,saved)
    return saved


def run(source='all'):
    spec_path = ROOT/'research/asr_v6_data.json'
    spec = json.loads(spec_path.read_text())
    out = ROOT/'data_research/asr_v6'
    out.mkdir(exist_ok=True)
    checkpoint=out/('collection_'+source+'.json')
    if checkpoint.exists() and json.loads(checkpoint.read_text())['source_sha256']!=sha(Path(__file__)):
        raise ValueError('Collector changed: preserve this versioned dataset; choose a new output version')
    symbols = sorted(set(pd.read_csv(ROOT/'research/frozen_universe_v4.csv').symbol)-{'sz000564'})
    symbols = sorted(set(symbols)|set(spec['controls']))
    sources = ['st','actions'] if source=='all' else [source]
    for item in sources:
        (out/item).mkdir(exist_ok=True)
    jobs = [(item,s,out,spec['start'],spec['data_cutoff'],spec['collection']['attempts'],
             spec['collection']['timeout_seconds_per_request']) for item in sources for s in symbols]
    results = []
    with ThreadPoolExecutor(max_workers=spec['collection']['workers']) as pool:
        for result in pool.map(collect_one,jobs):
            results.append(result)
            if len(results)%25==0 or not result['ok']:
                print('ASR reference',len(results),'/',len(jobs),result['source'],result['symbol'],result['ok'],flush=True)
            dump(out/('collection_'+source+'.json'),dict(spec_sha256=sha(spec_path),
                   source_sha256=sha(Path(__file__)),requested_symbols=symbols,results=results,
                   complete=len(results)==len(jobs),download_success_is_qualification=False))
    print('COLLECTION COMPLETE',source,len(results),'successful',sum(r['ok'] for r in results),flush=True)


if __name__=='__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--source',choices=['all','st','actions'],default='all')
    p.add_argument('--worker',choices=['st','actions'])
    p.add_argument('--symbol');p.add_argument('--output');p.add_argument('--start');p.add_argument('--end')
    a = p.parse_args()
    worker(a.worker,a.symbol,a.output,a.start,a.end) if a.worker else run(a.source)
