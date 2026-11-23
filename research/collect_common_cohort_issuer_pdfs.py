"""Run the existing bounded PDF worker on a registered multi-issuer packet."""
from datetime import datetime, timezone
import json
import subprocess
import sys
import time

from run_cash_conservation_v139 import ROOT, read, sha, write


def collect(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Changed preregistered issuer documents')
    for name,digest in spec['frozen_sha256'].items():
        if sha(name)!=digest:
            raise ValueError('Changed issuer evidence: '+name)
    documents=spec['documents']
    registered={row['announcement_id'] for row in documents}
    if len(registered)!=len(documents):
        raise ValueError('Duplicate announcement request')
    if sum('cached' not in row for row in documents)!=spec['maximum_new_requests']:
        raise ValueError('Issuer PDF request count differs from registration')
    output,public=ROOT/spec['data_directory'],ROOT/spec['report_directory']
    output.mkdir(parents=True,exist_ok=False)
    public.mkdir(parents=True,exist_ok=False)
    results=[]
    stopped=None
    last_started=None
    attempts=0
    for number,doc in enumerate(documents):
        result=dict(announcement_id=doc['announcement_id'],url=doc['url'],ok=False)
        if cached:=doc.get('cached'):
            if sha(cached['file'])!=cached['sha256']:
                raise ValueError('Changed reusable PDF for '+doc['announcement_id'])
            result.update(ok=True,reused=True,response=cached)
        elif stopped:
            result['error']='UNATTEMPTED_AFTER_SOURCE_STOP'
        else:
            if last_started is not None:
                time.sleep(max(0,1-(time.monotonic()-last_started)))
            last_started=time.monotonic()
            attempts+=1
            try:
                proc=subprocess.run([sys.executable,'research/collect_previous_session_documents_v100.py',
                    'worker',protocol,str(number)],cwd=ROOT,capture_output=True,text=True,
                    timeout=spec['process_deadline_seconds'])
                if proc.returncode==0:
                    result.update(ok=True,response=json.loads(proc.stdout))
                else:
                    result['error']=proc.stderr[-1600:]
                    if any(f'{code} Client Error' in proc.stderr for code in (401,403,429)):
                        stopped=result['error']
            except subprocess.TimeoutExpired:
                result['error']='PROCESS_HARD_TIMEOUT_CHILD_KILLED_AND_REAPED'
        write(output/(doc['announcement_id']+'_attempt.json'),result)
        results.append(result)
        if (number+1)%10==0 or number+1==len(documents):
            print('Issuer PDFs',number+1,'/',len(documents),'network requests',attempts,flush=True)
    write(public/'collection.json',dict(protocol_sha256=sha(protocol),verified_at=datetime.now(timezone.utc).isoformat(),
        results=results,attempted_http_requests=attempts,reused=sum(r.get('reused',False) for r in results),
        successful=sum(r['ok'] for r in results),source_stop=stopped,qualified_win_rate=None))


if __name__=='__main__':
    collect(sys.argv[1])
