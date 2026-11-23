"""Run the existing bounded document worker for a registered issuer packet."""
from datetime import datetime, timezone
import json
import subprocess
import sys

from collect_previous_session_documents_v100 import ROOT, read, sha, write


def run(protocol):
    spec=read(ROOT/protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered source packet')
    for name,digest in spec['frozen_sha256'].items():
        if sha(ROOT/name)!=digest:
            raise ValueError('Changed collection input: '+name)
    documents=spec['documents']
    if (not 0<len(documents)<=8 or spec['max_http_requests']!=len(documents)
        or len({d['announcement_id'] for d in documents})!=len(documents)
        or spec['process_deadline_seconds']!=12 or not 0<spec['max_document_bytes']<=8388608):
        raise ValueError('Invalid packet budget')
    data,public=ROOT/spec['data_directory'],ROOT/spec['report_directory']
    if data.exists() or public.exists():
        raise FileExistsError('Do not overwrite source receipts')
    data.mkdir(parents=True)
    public.mkdir(parents=True)
    results=[]
    for index,document in enumerate(documents):
        result=dict(announcement_id=document['announcement_id'],url=document['url'],attempts=1)
        try:
            worker=subprocess.run([sys.executable,'research/collect_previous_session_documents_v100.py','worker',protocol,str(index)],
                cwd=ROOT,capture_output=True,text=True,timeout=spec['process_deadline_seconds'])
            result.update(ok=worker.returncode==0,returncode=worker.returncode)
            if result['ok']:
                result['response']=json.loads(worker.stdout)
            else:
                result.update(stderr=worker.stderr,stdout=worker.stdout)
        except subprocess.TimeoutExpired:
            result.update(ok=False,error='PROCESS_HARD_TIMEOUT_CHILD_KILLED_AND_REAPED')
        results.append(result)
    write(public/'collection.json',dict(collected_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(ROOT/protocol),
        results=results,attempted_http_requests=len(results),max_http_requests=len(documents),qualified_win_rate=None))
    print('Originals collected',sum(r['ok'] for r in results),'of',len(documents))


if __name__=='__main__':
    run(sys.argv[1])
