"""Follow the registered generic correction and missing-zero source leads."""
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader
from pypdf.errors import PdfReadError

import collect_primary_repair_v34 as transport

ROOT=Path(__file__).resolve().parent
PUB=ROOT/'reports_v3/asr_v49'
DATA=ROOT/'data_research/asr_v49'
SPEC='research/asr_v49_supplement_plan.json'


def run():
    assert not (PUB/'supplement_documents.json').exists()
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',SPEC],cwd=ROOT,text=True).strip()
    assert (ROOT/SPEC).read_bytes()==subprocess.check_output(['git','show',commit+':'+SPEC],cwd=ROOT)
    spec=json.loads((ROOT/SPEC).read_text())
    for path,digest in spec['input_sha256'].items():assert transport.sha(ROOT/path)==digest,path
    original=json.loads((ROOT/'research/asr_v49_collection_plan.json').read_text())
    transport.PUB,transport.DATA=PUB,DATA
    collector=transport.Collector(original)
    documents=[]
    for row in spec['documents']:
        document=dict(row,source_reviewed=False)
        try:
            collector.session.headers['Referer']='https://www.szse.cn/' if row['channel']=='szse' else 'https://www.cninfo.com.cn/'
            path=collector.request('supplement_'+row['channel']+'_'+row['announcement_id'],'GET',row['url'])
            assert path.read_bytes().startswith(b'%PDF'),'Non-PDF source retained without execution'
            pages=[dict(page=i+1,text=p.extract_text() or '') for i,p in enumerate(PdfReader(path).pages)]
            assert pages
            document.update(source_file=str(path.relative_to(ROOT)),source_sha256=transport.sha(path),pages=pages,source_available=True)
        except (AssertionError,ValueError,KeyError,TypeError,PdfReadError) as exc:
            document.update(source_available=False,error=repr(exc))
        documents.append(document)
        transport.save(PUB/'supplement_documents.json',documents)
        print('SUPPLEMENT',row['channel'],row['announcement_id'],document['source_available'],flush=True)
    transport.save(PUB/'supplement_summary.json',dict(registration_commit=commit,
        documents=len(documents),available_documents=sum(d['source_available'] for d in documents),
        total_network_requests=len(collector.records),total_new_pdf_responses=sum(r.get('is_pdf',False) for r in collector.records),
        source_reviewed=False,new_replay_run=False,qualified_win_rate=None))


if __name__=='__main__':
    run()
