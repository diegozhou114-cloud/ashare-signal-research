"""Budgeted public-rule discovery. Search bytes are never verified rule evidence."""
from datetime import datetime, timezone
from hashlib import sha256
import json

import requests

from asr_reference_ingest import ROOT, dump

DATA = ROOT/'data_research/asr_v20/http'
MANIFEST = ROOT/'reports_v3/asr_v20/http_manifest.json'


def fetch(name,url):
    records = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else []
    spec = json.loads((ROOT/'research/asr_v20_holding_tax.json').read_text())
    if len(records) >= spec['collection']['maximum_requests']: raise ValueError('Request budget exhausted')
    if sum(r.get('file','').endswith('.pdf') for r in records) >= spec['collection']['max_documents']:
        raise ValueError('Document budget exhausted')
    DATA.mkdir(parents=True,exist_ok=True);MANIFEST.parent.mkdir(exist_ok=True)
    row = dict(name=name,url=url,requested_at=datetime.now(timezone.utc).isoformat())
    try:
        response = requests.get(url,timeout=18,headers={'User-Agent':'Mozilla/5.0 (public financial research)'})
        payload = response.content;h = sha256(payload).hexdigest()
        ext = '.pdf' if payload.startswith(b'%PDF') else '.html'
        path = DATA/(name+'__'+h[:12]+ext);path.write_bytes(payload)
        row.update(status_code=response.status_code,final_url=response.url,file=str(path.relative_to(ROOT)),sha256=h,bytes=len(payload))
    except requests.RequestException as exc: row['error'] = str(exc)
    records.append(row);dump(MANIFEST,records)
    return row


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser();p.add_argument('name');p.add_argument('url');args = p.parse_args()
    print(json.dumps(fetch(args.name,args.url),ensure_ascii=False))
