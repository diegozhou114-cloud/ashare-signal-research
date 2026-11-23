"""Two bounded public search requests for source discovery, never status proof."""
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def worker(protocol,index):
    import requests
    spec=json.loads((ROOT/protocol).read_text());query=spec['queries'][index]
    session=requests.Session();session.trust_env=False
    with session.get(query['url'],timeout=(3,5),allow_redirects=False,stream=True) as response:
        body=bytearray()
        for chunk in response.iter_content(65536):
            body.extend(chunk)
            if len(body)>2*1024*1024:raise ValueError('Search response too large')
        path=ROOT/spec['data_directory']/(str(index)+'.html.gz')
        with path.open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as output:output.write(body)
        print(json.dumps(dict(http_status=response.status_code,file=str(path.relative_to(ROOT)),sha256=sha(path),bytes=len(body),encoding=response.encoding)))


def run(protocol):
    spec=json.loads((ROOT/protocol).read_text())
    for p,h in spec['frozen_sha256'].items():assert sha(ROOT/p)==h,p
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    output=ROOT/spec['data_directory'];public=ROOT/spec['report_directory']
    assert not output.exists() and not public.exists() and len(spec['queries'])==spec['max_http_requests']==2
    output.mkdir(parents=True);public.mkdir(parents=True);results=[]
    for index,query in enumerate(spec['queries']):
        record=dict(query=query,attempts=1)
        try:
            result=subprocess.run([sys.executable,str(Path(__file__).resolve()),'worker',protocol,str(index)],cwd=ROOT,capture_output=True,text=True,timeout=12)
            record.update(returncode=result.returncode,stderr=result.stderr)
            if result.returncode:record['stdout']=result.stdout
            else:record['response']=json.loads(result.stdout)
        except subprocess.TimeoutExpired:record['error']='PROCESS_TIMEOUT_KILLED_AND_REAPED'
        results.append(record)
    receipt=dict(phase='v98-public-source-discovery-only',collected_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(ROOT/protocol),results=results,attempted_http_requests=2,implicit_retries=0,redirects_followed=0,
        search_results_are_not_status_proof=True,no_model_or_execution_changes=True)
    with (public/'discovery.json').open('x') as out:json.dump(receipt,out,ensure_ascii=False,indent=2);out.write('\n')
    print(json.dumps(receipt,ensure_ascii=False))


if __name__=='__main__':
    if sys.argv[1]=='worker':worker(sys.argv[2],int(sys.argv[3]))
    else:run(sys.argv[1])
