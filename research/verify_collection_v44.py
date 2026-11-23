"""Audit frozen batch selection, HTTP bytes, pagination and PDF text, not terms."""
import hashlib
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v44'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((PUB/name).read_text())


def verify():
    name = 'research/asr_v44_primary_batch.json'
    raw = (ROOT/name).read_bytes()
    assert raw==subprocess.check_output(['git','show','8b64903:'+name],cwd=ROOT)
    spec = json.loads(raw)
    for p,h in spec['input_sha256'].items():
        assert sha(ROOT/p)==h, p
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
    pages = 0
    for d in docs:
        p = ROOT/d['source_file']
        assert d['source_available'] and p.read_bytes().startswith(b'%PDF') and sha(p)==d['source_sha256']
        text = [p.extract_text() or '' for p in PdfReader(p).pages]
        assert text==[p['text'] for p in d['pages']] and all(t.strip() for t in text)
        pages += len(text)
    result = dict(status='PASS_COLLECTION_ONLY',registration_commit='8b64903',
        input_hashes_verified=len(spec['input_sha256']),complete_directories=len(directories),
        raw_directory_rows=raw_rows,unique_directory_rows=raw_rows-duplicate_rows,
        exact_duplicate_rows=duplicate_rows,unique_selected_documents=len(docs),pdf_pages_reextracted=pages,
        network_requests=len(requests),all_http200=True,source_reviewed=False,
        terms_qualified=False,new_actions_adapted=0,new_replay_run=False,qualified_win_rate=None,
        output_sha256={n:sha(PUB/n) for n in ['collection_summary.json','directories.json','documents.json','requests.json']})
    with (PUB/'collection_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    verify()
