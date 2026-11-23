"""Audit frozen batch selection, HTTP bytes, pagination and PDF text, not terms."""
import hashlib
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v47'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((PUB/name).read_text())


def verify():
    name = 'research/asr_v47_primary_batch.json'
    raw = (ROOT/name).read_bytes()
    assert raw==subprocess.check_output(['git','show','216aac1:'+name],cwd=ROOT)
    spec = json.loads(raw)
    for p,h in spec['input_sha256'].items():
        assert sha(ROOT/p)==h, p
    protocol=json.loads((ROOT/'research/asr_v47_collection_protocol.json').read_text())
    for p,h in protocol['input_sha256'].items():assert sha(ROOT/p)==h,p
    amendment_path=ROOT/'research/asr_v47_audit_amendment.json'
    amendment=json.loads(amendment_path.read_text())
    assert amendment_path.read_bytes()==subprocess.check_output(['git','show','HEAD:research/asr_v47_audit_amendment.json'],cwd=ROOT)
    for p,h in amendment['input_sha256'].items():assert sha(ROOT/p)==h,p
    reused=saved('cache_reuse.json')
    for r in reused:
        assert sha(ROOT/r['file'])==r['sha256'] and not r['new_http_request']
        old=json.loads((ROOT/r['prior_manifest']).read_text())
        assert any(x['key']==r['key'] and x.get('status_code')==200 and x['file']==r['file'] and x['sha256']==r['sha256'] for x in old)
    requests, directories, docs = [saved(n+'.json') for n in ['requests','directories','documents']]
    assert len(requests)<=spec['collection']['maximum_requests']
    assert len(docs)<=spec['collection']['maximum_pdf_documents']
    for r in requests:
        assert r['state']=='RESPONSE' and r['status_code']==200
        assert sha(ROOT/r['file'])==r['sha256']
    assert len(directories)==len(spec['events'])==28
    expected_docs, raw_rows, duplicate_rows = set(), 0, 0
    for e,d in zip(spec['events'],directories):
        assert d['index']==e['index'] and d['symbol']==e['symbol'] and d['complete']
        seen, count, duplicates = {}, 0, []
        for r in d['receipts']:
            assert sha(ROOT/r['file'])==r['sha256']
            body = json.loads((ROOT/r['file']).read_text())
            rows = body.get('announcements') or []
            assert body['totalAnnouncement']==d['total_raw_rows']
            assert len(rows)==min(30,d['total_raw_rows']-(r['page']-1)*30)
            assert all(a['secCode']==e['symbol'][2:] for a in rows)
            for position,a in enumerate(rows):
                ident = str(a['announcementId'])
                if ident in seen:
                    assert seen[ident] == a, ('Conflicting duplicate', ident)
                    duplicates.append(dict(announcement_id=ident,raw_position=count+position))
                else:
                    seen[ident] = a
            count += len(rows)
        assert count==d['total_raw_rows'] and set(seen)=={r['announcement_id'] for r in d['announcements']}
        assert all(seen[r['announcement_id']] == r['raw'] for r in d['announcements'])
        assert duplicates == d['exact_duplicate_rows']
        duplicate_rows += len(duplicates)
        raw_rows += count
        for r in d['announcements']:
            if any(w in r['title'] for w in spec['collection']['issuer_subjects']) and any(w in r['title'] for w in spec['collection']['issuer_actions']):
                expected_docs.add(r['announcement_id'])
    assert expected_docs=={d['announcement_id'] for d in docs}
    pages, empty = 0, []
    for d in docs:
        p = ROOT/d['source_file']
        assert d['source_available'] and p.read_bytes().startswith(b'%PDF') and sha(p)==d['source_sha256']
        text = [p.extract_text() or '' for p in PdfReader(p).pages]
        assert text==[p['text'] for p in d['pages']]
        empty += [(d['announcement_id'],i+1,d['source_sha256']) for i,t in enumerate(text) if not t.strip()]
        pages += len(text)
    assert empty==[(r['announcement_id'],r['page'],r['source_sha256']) for r in amendment['empty_text_pages']]
    result = dict(status='PASS_COLLECTION_ONLY',registration_commit='216aac1',
        input_hashes_verified=len(spec['input_sha256']),complete_directories=len(directories),
        raw_directory_rows=raw_rows,unique_directory_rows=raw_rows-duplicate_rows,
        exact_duplicate_rows=duplicate_rows,unique_selected_documents=len(docs),pdf_pages_reextracted=pages,
        network_requests=len(requests),reused_exact_responses=len(reused),all_new_http200=True,source_reviewed=False,
        empty_text_pages=len(empty),empty_text_page_visual_review_required=True,text_reextraction_exact=True,
        terms_qualified=False,new_actions_adapted=0,new_replay_run=False,qualified_win_rate=None,
        output_sha256={n:sha(PUB/n) for n in ['collection_summary.json','directories.json','documents.json','requests.json','cache_reuse.json']})
    with (PUB/'collection_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    verify()
