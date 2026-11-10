"""Budgeted serial primary-source collection for all remaining asr blockers."""
from datetime import datetime, timezone
import json
import subprocess
import uuid

import requests
from pypdf import PdfReader

from asr_reference_ingest import ROOT, dump, sha

SPEC = ROOT/'research/asr_v23_remaining_blockers.json'
DATA = ROOT/'data_research/asr_v23'
PUB = ROOT/'reports_v3/asr_v23'


def checked_spec():
    original = subprocess.check_output(['git','show','33b2e4b:research/asr_v23_remaining_blockers.json'],cwd=ROOT)
    if SPEC.read_bytes() != original: raise ValueError('Changed v23 registration')
    spec = json.loads(original)
    for p,h in spec['frozen_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed frozen input: '+p)
    return spec


def request(name,method,url,**kwargs):
    budget = json.loads(SPEC.read_text())['collection'];directory = DATA/'http';directory.mkdir(parents=True,exist_ok=True);PUB.mkdir(exist_ok=True)
    manifest = PUB/'http_manifest.json';rows = json.loads(manifest.read_text()) if manifest.exists() else []
    for attempt in range(budget['attempts']):
        if len(rows) >= budget['maximum_requests']: raise ValueError('Request budget exhausted')
        row = dict(name=name,method=method,url=url,query={k:v for k,v in kwargs.items() if k in ['params','data','json']},
            requested_at=datetime.now(timezone.utc).isoformat(),ok=False,attempt=attempt+1)
        try:
            response = requests.request(method,url,timeout=(5,budget['timeout_seconds']),**kwargs)
            suffix = '.pdf' if response.content.startswith(b'%PDF') else '.bin'
            if suffix == '.pdf' and len(list(directory.glob('*.pdf'))) >= budget['max_documents']:
                raise ValueError('PDF budget exhausted')
            path = directory/(name+'__'+uuid.uuid4().hex[:12]+suffix);path.write_bytes(response.content)
            row.update(status_code=response.status_code,final_url=response.url,file=str(path.relative_to(ROOT)),
                sha256=sha(path),bytes=len(response.content),ok=response.status_code == 200)
        except requests.RequestException as exc: row['error'] = str(exc)[:500]
        rows.append(row);dump(manifest,rows)
        if row['ok']: return path,row
    raise ValueError('HTTP failed: '+str(row))


def document(name,url,**metadata):
    path,receipt = request(name,'GET',url)
    if not path.read_bytes().startswith(b'%PDF'): raise ValueError('Not a PDF')
    reader = PdfReader(path);text = DATA/'text'/(receipt['sha256']+'.txt');text.parent.mkdir(exist_ok=True)
    text.write_text('\n'.join('PAGE '+str(i+1)+'\n'+(p.extract_text() or '') for i,p in enumerate(reader.pages)))
    return dict(metadata,url=url,file=str(path.relative_to(ROOT)),sha256=receipt['sha256'],text_file=str(text.relative_to(ROOT)),
        text_sha256=sha(text),pages=len(reader.pages))
