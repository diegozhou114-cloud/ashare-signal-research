"""Collect four new registered PDFs and retain four fingerprinted prior sources."""
from copy import deepcopy
import json
import subprocess

from pypdf import PdfReader
import collect_primary_repair_v34 as transport

ROOT=transport.ROOT
PUB=ROOT/'reports_v3/asr_v46/supplement'
DATA=ROOT/'data_research/asr_v46/supplement'


def collect():
    name='research/asr_v46_settlement_supplement.json'
    raw=(ROOT/name).read_bytes()
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',name],cwd=ROOT,text=True).strip()
    assert raw==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
    spec=json.loads(raw)
    for name,h in spec['input_sha256'].items():assert transport.sha(ROOT/name)==h,name
    PUB.mkdir(parents=True,exist_ok=True)
    assert not (PUB/'collection_summary.json').exists()
    transport.PUB,transport.DATA=PUB,DATA
    collector=transport.Collector(spec);docs=[]
    for row in spec['documents']:
        d=dict(row)
        if 'reuse_source' in row:
            reuse=row['reuse_source']
            prior=next(x for x in json.loads((ROOT/reuse['documents']).read_text()) if x['announcement_id']==row['announcement_id'])
            assert prior['symbol']==row['symbol'] and prior['source_sha256']==reuse['source_sha256']
            path=ROOT/reuse['source_file'];assert transport.sha(path)==reuse['source_sha256']
            assert prior['source_file']==reuse['source_file'] and prior['source_available']
            d.update(source_file=prior['source_file'],source_sha256=prior['source_sha256'],source_available=True,
                source_reviewed=False,pages=deepcopy(prior['pages']),reused_prior_source=True,new_http_request=False)
        else:
            path=collector.request('pdf_'+row['announcement_id'],'GET',row['url'])
            assert path.read_bytes().startswith(b'%PDF')
            d.update(source_file=str(path.relative_to(ROOT)),source_sha256=transport.sha(path),source_available=True,
                source_reviewed=False,pages=[dict(page=i+1,text=p.extract_text() or '') for i,p in enumerate(PdfReader(path).pages)],
                reused_prior_source=False,new_http_request=True)
        docs.append(d);transport.save(PUB/'documents.json',docs)
        print('DOCUMENT',row['announcement_id'],'REUSED' if d['reused_prior_source'] else 'NEW',len(d['pages']),flush=True)
    transport.save(PUB/'collection_summary.json',dict(documents=len(docs),available_documents=len(docs),
        new_documents=sum(d['new_http_request'] for d in docs),reused_documents=sum(d['reused_prior_source'] for d in docs),
        extracted_or_reused_pages=sum(len(d['pages']) for d in docs),network_requests=len(collector.records),
        source_reviewed=False,qualified_win_rate=None))


if __name__=='__main__':collect()
