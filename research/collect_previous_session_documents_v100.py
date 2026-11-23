"""Bounded issuer-document collection for the previous-session v100 source gap."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlparse

ROOT=Path(__file__).resolve().parents[1]


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_text())


def write(path,value):
    with path.open('x') as handle:json.dump(value,handle,ensure_ascii=False,indent=2);handle.write('\n')


def worker(protocol,index):
    import requests
    from requests.adapters import HTTPAdapter
    spec=read(ROOT/protocol);source=spec['documents'][index]
    assert urlparse(source['url']).netloc=='static.cninfo.com.cn'
    session=requests.Session();session.trust_env=False
    session.mount('https://',HTTPAdapter(max_retries=0))
    payload=bytearray();started=time.monotonic()
    with session.get(source['url'],timeout=(3,5),allow_redirects=False,stream=True) as response:
        status=response.status_code;response.raise_for_status()
        assert status==200
        for chunk in response.iter_content(65536):
            payload.extend(chunk)
            if len(payload)>spec['max_document_bytes']:raise ValueError('Document exceeds frozen bound')
    assert payload.startswith(b'%PDF-')
    target=ROOT/spec['data_directory']/(source['announcement_id']+'.pdf')
    with target.open('xb') as handle:handle.write(payload)
    print(json.dumps(dict(http_status=status,bytes=len(payload),elapsed_seconds=time.monotonic()-started,
                         file=str(target.relative_to(ROOT)),sha256=sha(target))))


def collect(protocol):
    spec=read(ROOT/protocol)
    for name,h in spec['frozen_sha256'].items():assert sha(ROOT/name)==h,name
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    data=ROOT/spec['data_directory'];public=ROOT/spec['report_directory']
    if data.exists() or public.exists():raise FileExistsError('Do not overwrite any collection attempt')
    data.mkdir(parents=True);public.mkdir(parents=True)
    assert len(spec['documents'])==spec['max_http_requests']==2
    results=[]
    for index,source in enumerate(spec['documents']):
        record=dict(announcement_id=source['announcement_id'],url=source['url'],attempts=1)
        try:
            result=subprocess.run([sys.executable,str(Path(__file__).resolve()),'worker',protocol,str(index)],
                cwd=ROOT,capture_output=True,text=True,timeout=spec['process_deadline_seconds'])
            record.update(returncode=result.returncode,stderr=result.stderr)
            if result.returncode:record.update(ok=False,stdout=result.stdout)
            else:record.update(ok=True,response=json.loads(result.stdout))
        except subprocess.TimeoutExpired:
            record.update(ok=False,error='PROCESS_HARD_TIMEOUT_CHILD_KILLED_AND_REAPED')
        results.append(record);write(data/(source['announcement_id']+'_attempt.json'),record)
    write(public/'collection.json',dict(phase='v100-previous-session-issuer-document-packet',
        collected_at=datetime.now(timezone.utc).isoformat(),registration_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        protocol_sha256=sha(ROOT/protocol),results=results,max_http_requests=2,attempted_http_requests=2,
        implicit_retries=0,redirects_followed=0,collection_is_status_proof=False,
        no_model_or_execution_changes=True,qualified_win_rate=None,whole_history_net_metrics=None))
    print(json.dumps(dict(documents_ok=sum(r['ok'] for r in results),attempted_http_requests=2)))


if __name__=='__main__':
    if sys.argv[1]=='worker':worker(sys.argv[2],int(sys.argv[3]))
    else:collect(sys.argv[1])
