"""Verify directory coverage, generic corrections, response bytes and PDF text."""
from collections import Counter
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import subprocess
from zoneinfo import ZoneInfo

from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v49'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(path):
    return json.loads((ROOT/path).read_text())


def verify():
    for name,commit in [('research/asr_v49_collection_plan.json','9348129'),
                        ('research/asr_v49_supplement_plan.json','e7129a8')]:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
        for path,digest in saved(name)['input_sha256'].items():assert sha(ROOT/path)==digest,path
    spec=saved('research/asr_v49_collection_plan.json')
    supplement=saved('research/asr_v49_supplement_plan.json')
    requests=saved('reports_v3/asr_v49/requests.json')
    initial=saved('reports_v3/asr_v49/initial_requests.json')
    assert requests[:len(initial)]==initial and len(initial)==15
    assert len(requests)<=spec['collection']['maximum_requests']==40
    assert sum(r.get('is_pdf',False) for r in requests)<=spec['collection']['maximum_pdf_documents']==10
    for r in requests:
        assert r['state']=='RESPONSE' and r['status_code']==200
        assert sha(ROOT/r['file'])==r['sha256']
    reused=saved('reports_v3/asr_v49/cache_reuse.json')
    for r in reused:
        assert not r['new_http_request'] and sha(ROOT/r['file'])==r['sha256']
        assert any(old['key']==r['key'] and old.get('status_code')==200 and old['file']==r['file'] and old['sha256']==r['sha256'] for old in saved(r['prior_manifest']))
    receipts={r['file']:r for r in requests+reused}
    directories=saved('reports_v3/asr_v49/directories.json')
    assert {(d['channel'],d['symbol']) for d in directories}=={(c,e['symbol']) for c in ['cninfo','szse'] for e in spec['events']}
    expected,all_rows,generic=set(),{},set()
    raw_rows=0
    for directory in directories:
        assert directory['complete']
        event=next(e for e in spec['events'] if e['symbol']==directory['symbol'])
        assert all(directory[k]==event[k] for k in ['index','query_start','query_end'])
        channel=directory['channel']
        raw=[]
        for receipt in directory['receipts']:
            r=receipts[receipt['file']]
            assert r['sha256']==receipt['sha256']
            body=json.loads((ROOT/receipt['file']).read_bytes())
            total,rows,size=(body['totalAnnouncement'],body.get('announcements') or [],30) if channel=='cninfo' else (body['announceCount'],body.get('data') or [],50)
            assert total==directory['total_raw_rows']
            assert len(rows)==min(size,max(0,total-(receipt['page']-1)*size))
            raw+=rows
        assert len(raw)==directory['total_raw_rows']
        raw_rows+=len(raw)
        seen={}
        for row in raw:
            if channel=='cninfo':
                ident=str(row['announcementId'])
                day=datetime.fromtimestamp(row['announcementTime']/1000,timezone.utc).astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat()
                assert row['secCode']==event['symbol'][2:]
            else:
                ident=str(row['annId']);day=row['publishTime'][:10]
                assert row['secCode']==[event['symbol'][2:]]
            assert event['query_start']<=day<=event['query_end']
            if ident in seen:assert seen[ident]==row
            seen[ident]=row
        assert set(seen)=={r['announcement_id'] for r in directory['announcements']}
        for row in directory['announcements']:
            ident=(channel,row['announcement_id'])
            assert row['raw']==seen[row['announcement_id']]
            all_rows[ident]=row
            subject=any(s in row['title'] for s in spec['collection']['issuer_subjects'])
            action=any(a in row['title'] for a in spec['collection']['issuer_actions'])
            annual='2012' in row['title'] and '年度股东大会' in row['title'] and '决议' in row['title']
            if subject and action or annual:expected.add(ident)
            if '更正公告' in row['title']:generic.add(ident)
    docs=saved('reports_v3/asr_v49/documents.json')
    assert {(d['channel'],d['announcement_id']) for d in docs}==expected
    additional=saved('reports_v3/asr_v49/supplement_documents.json')
    assert {(d['channel'],d['announcement_id']) for d in additional}=={(d['channel'],d['announcement_id']) for d in supplement['documents']}
    assert generic<={(d['channel'],d['announcement_id']) for d in docs+additional}
    unique={}
    for document in docs+additional:
        row=all_rows[(document['channel'],document['announcement_id'])]
        assert all(document[k]==row[k] for k in ['symbol','url','title','published_date'])
        assert document['source_available'] and not document['source_reviewed']
        path=ROOT/document['source_file']
        assert path.read_bytes().startswith(b'%PDF') and sha(path)==document['source_sha256']
        assert document['source_file'] in receipts
        text=[p.extract_text() or '' for p in PdfReader(path).pages]
        assert text==[p['text'] for p in document['pages']] and all(t.strip() for t in text)
        if document['source_sha256'] in unique:assert unique[document['source_sha256']]==text
        unique[document['source_sha256']]=text
    value=dict(status='PASS_COLLECTION_ONLY',network_requests=len(requests),new_pdf_responses=sum(r.get('is_pdf',False) for r in requests),
        status_counts=dict(Counter(str(r['status_code']) for r in requests)),reused_exact_responses=len(reused),
        complete_directories=len(directories),raw_directory_rows=raw_rows,selected_file_records=len(docs+additional),
        unique_pdf_bytes=len(unique),unique_pdf_pages=sum(len(p) for p in unique.values()),
        generic_correction_records_retained=len(generic),source_reviewed=False,new_actions_adapted=0,new_replay_run=False,qualified_win_rate=None,
        output_sha256={n:sha(PUB/n) for n in ['directories.json','documents.json','supplement_documents.json','requests.json','cache_reuse.json','initial_requests.json','collection_summary.json','supplement_summary.json']})
    with (PUB/'collection_verification.json').open('x') as handle:
        json.dump(value,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps(value,ensure_ascii=False))


if __name__=='__main__':
    verify()
