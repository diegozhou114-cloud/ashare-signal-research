"""One source-driven follow-up within the original v51 HTTP/PDF ceiling."""
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader
from pypdf.errors import PdfReadError

import collect_primary_repair_v34 as transport

ROOT = Path(__file__).resolve().parent
PUB = ROOT/'reports_v3/asr_v51/followup'
DATA = ROOT/'data_research/asr_v51/followup'
SPEC = 'research/asr_v51_followup_plan.json'


def selected(title):
    return (('2013' in title and ('年度报告摘要' in title or '年报摘要' in title)) or
            any(word in title for word in ['更正', '补充', '修订']))


def run():
    assert not PUB.exists(), 'Never overwrite a collection'
    commit = subprocess.check_output(['git','log','-1','--format=%H','--',SPEC],cwd=ROOT,text=True).strip()
    assert (ROOT/SPEC).read_bytes() == subprocess.check_output(['git','show',commit+':'+SPEC],cwd=ROOT)
    spec = json.loads((ROOT/SPEC).read_text())
    for path,digest in spec['input_sha256'].items():
        assert transport.sha(ROOT/path) == digest, path
    prior = json.loads((ROOT/spec['prior_requests']).read_text())
    assert len(prior) + spec['collection']['maximum_requests'] == spec['cumulative_maximum_requests']
    assert sum(r.get('is_pdf',False) for r in prior) + spec['collection']['maximum_pdf_documents'] == spec['cumulative_maximum_pdf_responses']
    transport.PUB,transport.DATA = PUB,DATA
    collector = transport.Collector(spec)
    orgs = {r['code']:r['orgId'] for r in json.loads((ROOT/spec['collection']['stock_map_file']).read_text())['stockList']}
    documents = []
    try:
        directory = collector.directory(spec['events'][0],orgs['600277'])
        directory['channel'] = 'cninfo'
    except (AssertionError,ValueError,KeyError,TypeError) as exc:
        directory = dict(symbol='sh600277',complete=False,error=repr(exc))
    transport.save(PUB/'directories.json',[directory])
    chosen = sorted((r for r in directory.get('announcements',[]) if selected(r['title'])),
                    key=lambda r:(r['published_date'],r['announcement_id']))
    for row in chosen:
        document = dict(row,source_reviewed=False)
        try:
            path = collector.request('pdf_'+row['announcement_id'],'GET',row['url'])
            assert path.read_bytes().startswith(b'%PDF'), 'Retain non-PDF without execution'
            pages = [dict(page=i+1,text=p.extract_text() or '') for i,p in enumerate(PdfReader(path).pages)]
            assert pages
            document.update(source_available=True,source_file=str(path.relative_to(ROOT)),
                            source_sha256=transport.sha(path),pages=pages)
        except (AssertionError,ValueError,KeyError,TypeError,PdfReadError) as exc:
            document.update(source_available=False,error=repr(exc))
        documents.append(document)
        transport.save(PUB/'documents.json',documents)
        print('DOCUMENT',row['announcement_id'],document['source_available'],flush=True)
    transport.save(PUB/'documents.json',documents)
    transport.save(PUB/'collection_summary.json',dict(registration_commit=commit,
        complete_directory=directory['complete'],selected_documents=len(chosen),
        available_documents=sum(d['source_available'] for d in documents),
        new_requests=len(collector.records),cumulative_requests=len(prior)+len(collector.records),
        cumulative_pdf_responses=sum(r.get('is_pdf',False) for r in prior+collector.records),
        new_market_replay=False,qualified_win_rate=None))
    print(json.dumps(json.loads((PUB/'collection_summary.json').read_text()),ensure_ascii=False),flush=True)


if __name__ == '__main__':
    run()
