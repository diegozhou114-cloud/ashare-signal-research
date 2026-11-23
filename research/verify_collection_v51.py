"""Verify complete returned directories and retain HTTP200 challenge pages as failures."""
import hashlib,json,re,subprocess
from pathlib import Path
from urllib.parse import urlparse,parse_qs
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v51'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def selected(title,rules):
    return (any(w in title for w in rules['issuer_subjects']+rules['correction_titles']) or
        ('2012' in title and '年度股东大会' in title and '决议' in title) or
        ('2012' in title and ('年度报告摘要' in title or '年报摘要' in title)))


def run():
    name='research/asr_v51_collection_plan.json'
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show','75e059c:'+name],cwd=ROOT)
    plan=json.loads((ROOT/name).read_text())
    for p,h in plan['input_sha256'].items():assert sha(ROOT/p)==h,p
    requests=json.loads((PUB/'requests.json').read_text())
    assert len(requests)<=24 and sum(r.get('is_pdf',False) for r in requests)<=8
    for r in requests:
        assert r['state']=='RESPONSE' and r['status_code']==200
        assert sha(ROOT/r['file'])==r['sha256'] and (ROOT/r['file']).stat().st_size==r['bytes']
        assert urlparse(r['key'][1]).hostname in plan['collection']['approved_source_hosts']
    directories=json.loads((PUB/'directories.json').read_text())
    docs=json.loads((PUB/'documents.json').read_text())
    assert len(directories)==2 and {d['channel'] for d in directories}=={'cninfo','sse'}
    expected=set();rows_count=0
    for d in directories:
        assert d['complete']
        gathered=[]
        for r in d['receipts']:
            assert sha(ROOT/r['file'])==r['sha256']
            raw=(ROOT/r['file']).read_text()
            if d['channel']=='cninfo':
                body=json.loads(raw);rows=body.get('announcements') or []
                assert body['totalAnnouncement']==d['total_raw_rows']
                assert len(rows)==min(30,max(0,d['total_raw_rows']-(r['page']-1)*30))
                assert all(x['secCode']=='600277' for x in rows)
            else:
                assert raw.startswith('asr_v51(') and raw.endswith(')')
                body=json.loads(raw[len('asr_v51('):-1]);rows=[x for g in body['result'] for x in g]
                assert body['pageHelp']['total']==d['total_raw_rows']
                assert body['result']==body['pageHelp']['data'] and body['pageHelp']['pageNo']==r['page']
                assert len(rows)==min(100,max(0,d['total_raw_rows']-(r['page']-1)*100))
                assert all(x['SECURITY_CODE']=='600277' for x in rows)
            gathered+=rows
        assert len(gathered)==d['total_raw_rows']
        assert len(gathered)==len(d['announcements'])
        assert {json.dumps(x,ensure_ascii=False,sort_keys=True) for x in gathered}=={json.dumps(x['raw'],ensure_ascii=False,sort_keys=True) for x in d['announcements']}
        rows_count+=len(gathered)
        for row in d['announcements']:
            assert row['symbol']=='sh600277' and '2013-03-01'<=row['published_date']<='2013-08-31'
            if selected(row['title'],plan['collection']):expected.add((d['channel'],row['announcement_id']))
    assert expected=={(d['channel'],d['announcement_id']) for d in docs}
    unique={};rejected=[]
    for d in docs:
        if d['source_available']:
            path=ROOT/d['source_file'];assert sha(path)==d['source_sha256'] and path.read_bytes().startswith(b'%PDF')
            raw=[p.extract_text() or '' for p in PdfReader(path).pages]
            assert raw==[p['text'] for p in d['pages']]
            unique[d['source_sha256']]=len(raw)
        else:
            receipts=[r for r in requests if r['key']==['GET',d['url'],None]]
            assert len(receipts)==1 and not receipts[0]['is_pdf']
            assert not (ROOT/receipts[0]['file']).read_bytes().startswith(b'%PDF')
            assert b'<script' in (ROOT/receipts[0]['file']).read_bytes().lower()
            rejected.append(dict(channel=d['channel'],announcement_id=d['announcement_id'],response_file=receipts[0]['file'],
                response_sha256=receipts[0]['sha256'],reason='HTTP200 HTML JavaScript challenge,not a PDF;not executed or accepted as document facts'))
    result=dict(status='PASS_COLLECTION_AUDIT_WITH_REJECTED_DOCUMENT_RESPONSES',registration_commit='75e059c',
        complete_directories=len(directories),raw_directory_rows=rows_count,file_records=len(docs),available_pdf_records=sum(d['source_available'] for d in docs),
        unique_pdf_documents=len(unique),unique_pdf_pages=sum(unique.values()),network_requests=len(requests),new_pdf_responses=sum(r['is_pdf'] for r in requests),
        rejected_document_responses=rejected,source_reviewed=False,all_selected_documents_available=not rejected,
        global_absence_of_correction_proven=False,new_replay_run=False,qualified_win_rate=None,
        input_sha256={str(p.relative_to(ROOT)):sha(p) for p in [PUB/'requests.json',PUB/'directories.json',PUB/'documents.json']})
    with (PUB/'collection_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ['rejected_document_responses','input_sha256']},ensure_ascii=False))


if __name__=='__main__':run()
