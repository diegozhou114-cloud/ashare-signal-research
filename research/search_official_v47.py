"""Retain bounded official-source discovery responses; HTTP success is not evidence approval."""
import json
import argparse
from pathlib import Path
import subprocess
import sys
from urllib.parse import urljoin,urlparse

from bs4 import BeautifulSoup

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import collect_primary_repair_v34 as transport

PUB=ROOT/'reports_v3/asr_v47/official_search'
DATA=ROOT/'data_research/asr_v47/official_search'


def run(urls, json_body=None):
    name='research/asr_v47_collection_protocol.json'
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show','4cd6a22:'+name],cwd=ROOT)
    protocol=json.loads((ROOT/name).read_text())
    for p,h in protocol['input_sha256'].items():assert transport.sha(ROOT/p)==h,p
    amendment=json.loads((ROOT/'research/asr_v47_audit_amendment.json').read_text())
    assert (ROOT/'research/asr_v47_audit_amendment.json').read_bytes()==subprocess.check_output(['git','show','HEAD:research/asr_v47_audit_amendment.json'],cwd=ROOT)
    rules=dict(protocol['blocker_search'])
    rules['approved_source_hosts']=rules['approved_source_hosts']+[amendment['added_official_host']]
    assert transport.sha(ROOT/amendment['host_evidence_file'])==amendment['host_evidence_sha256']
    spec=dict(collection=rules)
    transport.PUB,transport.DATA=PUB,DATA
    PUB.mkdir(parents=True,exist_ok=True)
    collector=transport.Collector(spec)
    assert json_body is None or len(urls)==1
    body=None if json_body is None else json.dumps(json.loads(json_body),ensure_ascii=False,separators=(',',':'))
    for url in urls or rules['seed_urls']:
        method='GET' if body is None else 'POST'
        identity=url if body is None else json.dumps([method,url,body],ensure_ascii=False)
        token=__import__('hashlib').sha256(identity.encode()).hexdigest()[:16]
        host=urlparse(url).hostname
        origin='https://www.sse.com.cn/' if host.endswith('sse.com.cn') else 'https://www.szse.cn/'
        collector.session.headers.update({'Referer':origin})
        if body is not None:collector.session.headers['Content-Type']='application/json'
        before=len(collector.records)
        try:
            path=collector.request('official_'+token,method,url,body)
        finally:
            for row in collector.records[before:]:
                row['request_headers']=dict(collector.session.headers)
            transport.save(collector.path,collector.records)
        if path.read_bytes().startswith(b'%PDF'):
            print(json.dumps(dict(url=url,file=str(path.relative_to(ROOT)),is_pdf=True),ensure_ascii=False),flush=True)
            continue
        soup=BeautifulSoup(path.read_bytes(),'html.parser')
        links=[]
        for node in soup.find_all(['a','script']):
            target=node.get('src') if node.name=='script' else node.get('href')
            if not target:continue
            full=urljoin(url,target)
            if urlparse(full).hostname in rules['approved_source_hosts']:
                links.append(dict(tag=node.name,url=full,text=node.get_text(' ',strip=True)))
        out=dict(url=url,source_file=str(path.relative_to(ROOT)),source_sha256=transport.sha(path),
                 text=soup.get_text(' ',strip=True),links=links,reviewed=False,method=method,data=body)
        transport.save(PUB/(token+'.json'),out)
        print(json.dumps(dict(url=url,file=str(path.relative_to(ROOT)),links=links),ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('urls',nargs='*')
    parser.add_argument('--json-body')
    args=parser.parse_args()
    run(args.urls,args.json_body)
