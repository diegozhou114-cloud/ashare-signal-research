"""Collect issuer directories for the frozen single-model interruption census."""
from collections import Counter
from datetime import datetime, timezone
import json
import subprocess
import sys

from asr_gap_catalog_v61 import append_page
from asr_gap_sources_v60 import PilotHTTP
from run_cash_conservation_v139 import ROOT, read, sha, write


def collect(protocol):
    spec = read(protocol)
    if (ROOT/protocol).read_bytes() != subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Issuer directory request set differs from registration')
    for path, digest in spec['frozen_sha256'].items():
        if sha(path) != digest:
            raise ValueError('Changed source scope: '+path)
    tasks = spec['issuer_windows']
    if len({(t['symbol'],t['ex_date']) for t in tasks}) != len(tasks):
        raise ValueError('Duplicate event window')
    output = ROOT/spec['data_directory']
    public = ROOT/spec['report_directory']
    output.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    raw = output/'http'
    raw.mkdir()
    http = PilotHTTP(raw,spec['maximum_requests'])
    stockmap = read(spec['stock_map'])['stockList']
    organizations = {row['code']:row['orgId'] for row in stockmap}
    manifests = []
    for index, task in enumerate(tasks):
        issuer = organizations.get(task['symbol'][2:])
        directory = dict(task, rows=[], aliases=[], pages=[], directory_complete=False, total=None)
        if issuer is None:
            directory['error'] = 'NO_ORGANIZATION_FOR_EXACT_SECURITY_CODE'
        elif http.stopped:
            directory['error'] = 'UNATTEMPTED_AFTER_SOURCE_STOP'
        else:
            seen = {}
            try:
                for page in range(1,spec['maximum_pages_per_window']+1):
                    form=dict(pageNum=str(page),pageSize='30',column='szse',tabName='fulltext',plate='',
                        stock=task['symbol'][2:]+','+issuer,searchkey='',secid='',category='',trade='',
                        seDate=task['query_start']+'~'+task['query_end'],sortName='time',sortType='asc',isHLtitle='true')
                    body, receipt = http.request('POST',spec['endpoint'],form)
                    directory['pages'].append(receipt)
                    total,rows,aliases,_=append_page(json.loads(body),task,page,directory['total'],seen)
                    directory['rows'].extend(rows)
                    directory['aliases'].extend(aliases)
                    directory['total']=total
                    if len(directory['rows'])+len(directory['aliases']) == total:
                        directory['directory_complete']=True
                        break
                if not directory['directory_complete']:
                    directory['error']='PAGINATION_LIMIT_WITH_REMAINDER'
            except (ValueError,KeyError,TypeError) as exc:
                directory['error']=f'{type(exc).__name__}: {exc}'
            except Exception:
                if not http.stopped:
                    raise
                directory['error']=http.stopped
        path=output/f'{index:03d}_{task["symbol"]}_{task["ex_date"]}.json'
        write(path,directory)
        candidates=[row for row in directory['rows']
                    if '实施公告' in row['title'] and any(w in row['title'] for w in ('分派','分配','分红'))]
        manifests.append(dict(symbol=task['symbol'],ex_date=task['ex_date'],signal_dates=task['signal_dates'],
            directory_complete=directory['directory_complete'],error=directory.get('error'),
            catalog_file=str(path.relative_to(ROOT)),catalog_sha256=sha(path),candidates=candidates))
        if (index+1)%10 == 0 or index+1 == len(tasks):
            print('Issuer windows',index+1,'/',len(tasks),'requests',http.calls,flush=True)
    counts=Counter('COMPLETE' if row['directory_complete'] else row['error'] for row in manifests)
    raw_file_sha256={str(path.relative_to(ROOT)):sha(path) for path in sorted(raw.iterdir())}
    write(public/'collection.json',dict(phase=spec['phase'],recorded_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol),window_status=dict(counts),requests=http.calls,source_stop=http.stopped,
        raw_file_sha256=raw_file_sha256,manifest=manifests,
        source_titles_only=True,qualified_win_rate=None))


if __name__ == '__main__':
    collect(sys.argv[1])
