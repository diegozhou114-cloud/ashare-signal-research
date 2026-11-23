"""Fetch only the two exact revised sources preregistered after v51."""
import json
from pathlib import Path
import subprocess
from pypdf import PdfReader
from pypdf.errors import PdfReadError
import collect_primary_repair_v34 as transport

ROOT=Path(__file__).resolve().parent
PUB=ROOT/'reports_v3/asr_v52'
DATA=ROOT/'data_research/asr_v52'
SPEC='research/asr_v52_collection_plan.json'


def run():
    assert not PUB.exists(),'Preserve prior collection'
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',SPEC],cwd=ROOT,text=True).strip()
    assert (ROOT/SPEC).read_bytes()==subprocess.check_output(['git','show',commit+':'+SPEC],cwd=ROOT)
    plan=json.loads((ROOT/SPEC).read_text())
    for path,digest in plan['input_sha256'].items():assert transport.sha(ROOT/path)==digest,path
    transport.PUB,transport.DATA=PUB,DATA
    collector=transport.Collector(plan)
    docs=[]
    for target in plan['source_targets']:
        d=dict(target,source_reviewed=False)
        try:
            path=collector.request('pdf_'+target['announcement_id'],'GET',target['url'])
            assert path.read_bytes().startswith(b'%PDF'),'Retain non-PDF without execution'
            pages=[dict(page=i+1,text=p.extract_text() or '') for i,p in enumerate(PdfReader(path).pages)]
            assert pages
            d.update(source_available=True,source_file=str(path.relative_to(ROOT)),source_sha256=transport.sha(path),pages=pages)
        except (AssertionError,ValueError,KeyError,TypeError,PdfReadError) as exc:
            d.update(source_available=False,error=repr(exc))
        docs.append(d);transport.save(PUB/'documents.json',docs)
        print('DOCUMENT',d['announcement_id'],d['source_available'],len(d.get('pages',[])),flush=True)
    result=dict(phase='v52-exact-source-collection-only',registration_commit=commit,
        selected_documents=len(docs),available_documents=sum(d['source_available'] for d in docs),
        pdf_pages=sum(len(d.get('pages',[])) for d in docs),new_requests=len(collector.records),
        new_pdf_responses=sum(r.get('is_pdf',False) for r in collector.records),
        new_market_replay=False,qualified_win_rate=None)
    transport.save(PUB/'collection_summary.json',result)
    print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=='__main__':run()
