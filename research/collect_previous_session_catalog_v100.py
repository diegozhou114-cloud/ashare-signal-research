"""One missing historical directory window, bounded to two publisher requests."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_gap_catalog_v61 import append_page
from asr_gap_sources_v60 import PilotHTTP, sha, write_json


def collect(protocol):
    spec=json.loads((ROOT/protocol).read_text())
    for p,h in spec['frozen_sha256'].items():assert sha(ROOT/p)==h,p
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    data=ROOT/spec['data_directory'];public=ROOT/spec['report_directory']
    if data.exists() or public.exists():raise FileExistsError('Never overwrite a source attempt')
    data.mkdir(parents=True);public.mkdir(parents=True);raw=data/'http';raw.mkdir()
    http=PilotHTTP(raw,spec['max_http_requests']);task=spec['task'];seen={};rows=[];aliases=[];total=None;complete=False;error=None
    mapping=json.loads((ROOT/spec['stock_map']).read_text())['stockList']
    org=[r['orgId'] for r in mapping if r['code']==task['symbol'][2:]]
    assert org==[spec['org_id']] and spec['max_http_requests']==spec['max_pages']==2
    try:
        for number in range(1,3):
            form=dict(pageNum=str(number),pageSize='30',column='szse',tabName='fulltext',plate='',
                stock=task['symbol'][2:]+','+org[0],searchkey='',secid='',category='',trade='',
                seDate=task['query_start']+'~'+task['query_end'],sortName='time',sortType='asc',isHLtitle='true')
            body,receipt=http.request('POST',spec['endpoint'],form)
            total,new,duplicates,count=append_page(json.loads(body),task,number,total,seen)
            rows.extend(new);aliases.extend(duplicates)
            if len(rows)+len(aliases)==total:complete=True;break
        if not complete:raise ValueError('Two-page limit reached; directory incomplete')
    except Exception as exc:error=type(exc).__name__+': '+str(exc)
    catalog=dict(**task,total=total,rows=rows,aliases=aliases,directory_complete=complete,error=error,
        source_scope='NEW_PREVIOUS_SESSION_WINDOW_TITLES_ONLY_NOT_REVIEWED')
    write_json(data/'catalog.json',catalog)
    summary=dict(phase='v100-new-previous-session-directory-window',collected_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),protocol_sha256=sha(ROOT/protocol),
        http_requests=http.calls,source_stop=http.stopped,directory_complete=complete,total=total,unique_rows=len(rows),error=error,
        titles_are_not_status_proof=True,new_classifications=0,new_fills=0,new_account_replays=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for p in data.rglob('*') if p.is_file()})
    write_json(public/'collection.json',summary);print(json.dumps(summary,ensure_ascii=False))


if __name__=='__main__':collect(sys.argv[1])
