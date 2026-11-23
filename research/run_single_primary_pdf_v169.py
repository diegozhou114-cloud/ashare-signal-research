"""Run the existing bounded document worker for one registered issuer original."""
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
    document,=spec['documents']
    if spec['max_http_requests']!=1 or spec['process_deadline_seconds']!=12 or not 0<spec['max_document_bytes']<=8388608:
        raise ValueError('Invalid packet budget')
    data,public=ROOT/spec['data_directory'],ROOT/spec['report_directory']
    if data.exists() or public.exists():
        raise FileExistsError('Do not overwrite source receipts')
    data.mkdir(parents=True)
    public.mkdir(parents=True)
    result=dict(announcement_id=document['announcement_id'],url=document['url'],attempts=1)
    try:
        worker=subprocess.run([sys.executable,'research/collect_previous_session_documents_v100.py','worker',protocol,'0'],
            cwd=ROOT,capture_output=True,text=True,timeout=spec['process_deadline_seconds'])
        result.update(ok=worker.returncode==0,returncode=worker.returncode)
        if result['ok']:
            result['response']=json.loads(worker.stdout)
        else:
            result.update(stderr=worker.stderr,stdout=worker.stdout)
    except subprocess.TimeoutExpired:
        result.update(ok=False,error='PROCESS_HARD_TIMEOUT_CHILD_KILLED_AND_REAPED')
    write(public/'collection.json',dict(collected_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(ROOT/protocol),
        results=[result],attempted_http_requests=1,max_http_requests=1,qualified_win_rate=None))
    print('Original collected',result['ok'])


if __name__=='__main__':
    run(sys.argv[1])
