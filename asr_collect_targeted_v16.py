"""Bounded serial evidence collection for the registered six asr associations."""
from datetime import datetime, timezone
import json
import uuid

import requests

from asr_reference_ingest import ROOT, dump, sha

SPEC = ROOT/'research/asr_v16_targeted_settlement.json'
DATA = ROOT/'data_research/asr_v16'
PUB = ROOT/'reports_v3/asr_v16'


def request(name, url, method='GET', **kwargs):
    directory = DATA/'http';directory.mkdir(parents=True,exist_ok=True)
    manifest = directory/'manifest.json'
    rows = json.loads(manifest.read_text()) if manifest.exists() else []
    budget = json.loads(SPEC.read_text())['collection']
    query = {k:v for k,v in kwargs.items() if k in ['params','data']}
    for r in rows:
        if (r['method'],r['url'],r['query'],r['ok']) == (method,url,query,True):
            path = directory/r['file']
            if sha(path) != r['sha256']: raise ValueError('Changed cached receipt')
            return path,r
    for _ in range(budget['attempts']):
        if len(rows) >= budget['maximum_requests']: raise ValueError('Request budget exhausted')
        row = dict(name=name,method=method,url=url,query=query,ok=False,observed_at=datetime.now(timezone.utc).isoformat())
        try:
            response = requests.request(method,url,timeout=(5,budget['timeout_seconds']),**kwargs)
            suffix = '.pdf' if response.content.startswith(b'%PDF') else '.bin'
            path = directory/(name+'__'+uuid.uuid4().hex[:12]+suffix);path.write_bytes(response.content)
            row.update(status=response.status_code,file=path.name,sha256=sha(path),response_url=response.url,ok=response.status_code == 200)
        except requests.RequestException as exc: row['error'] = str(exc)[:500]
        rows.append(row);dump(manifest,rows)
        if len(list(directory.glob('*.pdf'))) > budget['max_documents']: raise ValueError('PDF budget exhausted')
        if row['ok']: return path,row
    raise ValueError('HTTP failed: '+str(row))
