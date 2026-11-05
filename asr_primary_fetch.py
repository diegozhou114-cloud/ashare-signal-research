"""Bounded primary-document receipts; HTTP success is not content verification."""
from datetime import datetime,timezone
import json
import re
import uuid

import requests

from asr_reference_ingest import ROOT,dump,sha


def fetch(name,url):
    if not re.fullmatch('[a-z0-9_-]+',name):raise ValueError('Invalid evidence name')
    out=ROOT/'data_research/asr_v7/primary';out.mkdir(parents=True,exist_ok=True)
    manifest=out/'manifest.json'
    records=json.loads(manifest.read_text()) if manifest.exists() else []
    for r in records:
        if r['name']==name and r['url']==url and r.get('ok'):
            p=out/r['file']
            if sha(p)!=r['sha256']:raise ValueError('Primary receipt mutated')
            return p
    for attempt in [1,2]:
        if len(records)>=80:raise ValueError('Registered primary request budget exhausted')
        entry=dict(name=name,url=url,attempt=attempt,observed_at=datetime.now(timezone.utc).isoformat(),ok=False)
        try:
            response=requests.get(url,timeout=(5,20))
            extension='.pdf' if response.content.startswith(b'%PDF') else '.html'
            p=out/(name+'__'+uuid.uuid4().hex[:12]+extension);p.write_bytes(response.content)
            entry.update(status=response.status_code,response_url=response.url,file=p.name,sha256=sha(p),ok=response.status_code==200)
        except requests.RequestException as exc:entry['error']=str(exc)[:600]
        records.append(entry);dump(manifest,records)
        if entry['ok']:return p
    raise ValueError('Primary fetch failed: '+name)


def verified_receipt(url,expected):
    """Offline resolution by URL+content, independent of random receipt filenames."""
    out=ROOT/'data_research/asr_v7/primary'
    records=json.loads((out/'manifest.json').read_text())
    for r in records:
        if r.get('ok') and r['url']==url and r['sha256']==expected:
            path=out/r['file']
            if sha(path)!=expected:raise ValueError('Primary receipt mutated')
            return path
    raise ValueError('Missing reviewed primary receipt: '+url)


def materialize_reviewed():
    """Explicit network entry point; downloaded content must match reviewed hash."""
    groups=[('research/asr_v7_code_lineage.json','lineage'),
            ('research/asr_v7_verified_cash_events.json','event'),
            ('research/asr_v6_verified_cash_event.json','cmb'),
            ('research/asr_v7_primary_rules.json','rule')]
    for file,kind in groups:
        values=json.loads((ROOT/file).read_text())
        values=values['rules'] if kind=='rule' else ([values] if kind=='cmb' else values)
        for i,value in enumerate(values):
            name=value.get('primary_name',value.get('name',kind+'_'+str(i)))
            url=value.get('primary_url',value.get('url'))
            expected=value.get('primary_sha256',value.get('sha256'))
            path=fetch(name,url)
            if sha(path)!=expected:raise ValueError('Downloaded primary differs from reviewed version')
            print('REVIEWED RECEIPT',name,expected,flush=True)


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--reviewed',action='store_true')
    if p.parse_args().reviewed:materialize_reviewed()
