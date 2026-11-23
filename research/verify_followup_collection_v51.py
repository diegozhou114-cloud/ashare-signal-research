"""Reconstruct follow-up selection and budgets from retained official responses."""
import hashlib
import json
from pathlib import Path
import subprocess
from urllib.parse import urlparse

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v51/followup'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    name = 'research/asr_v51_followup_plan.json'
    assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show','3b9f179:'+name],cwd=ROOT)
    plan = json.loads((ROOT/name).read_text())
    for path,digest in plan['input_sha256'].items():
        assert sha(ROOT/path) == digest, path
    saved = lambda n: json.loads((PUB/(n+'.json')).read_text())
    requests = saved('requests')
    prior = json.loads((ROOT/plan['prior_requests']).read_text())
    assert len(requests) <= 9 and len(prior+requests) <= 24
    assert sum(r.get('is_pdf',False) for r in requests) <= 2
    assert sum(r.get('is_pdf',False) for r in prior+requests) <= 8
    for row in requests:
        assert row['state']=='RESPONSE' and row['status_code']==200
        assert urlparse(row['key'][1]).hostname in plan['collection']['approved_source_hosts']
        assert sha(ROOT/row['file'])==row['sha256'] and (ROOT/row['file']).stat().st_size==row['bytes']
    directory, = saved('directories')
    assert directory['complete'] and directory['symbol']=='sh600277'
    gathered = []
    for receipt in directory['receipts']:
        assert sha(ROOT/receipt['file'])==receipt['sha256']
        body=json.loads((ROOT/receipt['file']).read_text())
        rows=body['announcements'] or []
        assert body['totalAnnouncement']==directory['total_raw_rows']
        assert len(rows)==min(30,directory['total_raw_rows']-(receipt['page']-1)*30)
        assert all(r['secCode']=='600277' for r in rows)
        gathered.extend(rows)
    assert len(gathered)==47==directory['total_raw_rows']
    originals={str(r['announcementId']):r for r in gathered}
    assert len(originals)==47
    assert all(originals[r['announcement_id']]==r['raw'] for r in directory['announcements'])
    selected=lambda title: (('2013' in title and ('年度报告摘要' in title or '年报摘要' in title)) or
                            any(w in title for w in ['更正','补充','修订']))
    expected=[r for r in directory['announcements'] if selected(r['title'])]
    docs=saved('documents')
    assert {r['announcement_id'] for r in expected}=={d['announcement_id'] for d in docs}
    pages=0
    for document in docs:
        if document['source_available']:
            path=ROOT/document['source_file']
            assert sha(path)==document['source_sha256'] and path.read_bytes().startswith(b'%PDF')
            raw=[p.extract_text() or '' for p in PdfReader(path).pages]
            assert raw==[p['text'] for p in document['pages']]
            pages+=len(raw)
        else:
            assert document['error']=="ValueError('New PDF budget exhausted')"
    assert len(docs)==6 and sum(d['source_available'] for d in docs)==2 and pages==25
    result=dict(status='PASS_BOUNDED_COLLECTION_WITH_FOUR_UNAVAILABLE_SELECTIONS',
        directory_rows=47,selected_documents=6,available_documents=2,unavailable_documents=4,
        available_pages=25,new_requests=len(requests),cumulative_requests=len(prior+requests),
        cumulative_pdf_responses=sum(r.get('is_pdf',False) for r in prior+requests),
        all_selected_documents_available=False,new_market_replay=False,qualified_win_rate=None)
    with (PUB/'collection_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    run()
