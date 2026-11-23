"""Verify exact official requests, PDF bytes and independently reconstructed page selection."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v52'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    name='research/asr_v52_collection_plan.json'
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show','12196ac:'+name],cwd=ROOT)
    plan=json.loads((ROOT/name).read_text())
    for path,digest in plan['input_sha256'].items():assert sha(ROOT/path)==digest,path
    review=json.loads((ROOT/'research/asr_v52_source_review_plan.json').read_text())
    for path,digest in review['input_sha256'].items():assert sha(ROOT/path)==digest,path
    requests=json.loads((PUB/'requests.json').read_text());docs=json.loads((PUB/'documents.json').read_text())
    assert len(requests)<=8 and sum(r.get('is_pdf',False) for r in requests)<=2
    targets={d['announcement_id']:d for d in plan['source_targets']}
    assert set(targets)=={d['announcement_id'] for d in docs}=={'63778960','63778961'}
    for row in requests:
        assert row['state']=='RESPONSE' and row['status_code']==200
        assert row['key'] in [['GET',d['url'],None] for d in targets.values()]
        assert sha(ROOT/row['file'])==row['sha256'] and (ROOT/row['file']).stat().st_size==row['bytes']
    selected,total=[],0
    for d in docs:
        assert d['source_available'] and d['url']==targets[d['announcement_id']]['url']
        path=ROOT/d['source_file'];assert path.read_bytes().startswith(b'%PDF') and sha(path)==d['source_sha256']
        raw=[p.extract_text() or '' for p in PdfReader(path).pages]
        assert raw==[p['text'] for p in d['pages']];total+=len(raw)
        hits=[i+1 for i,text in enumerate(raw) if any(k in re.sub(r'\s+','',text) for k in plan['page_selection']['keywords'])]
        pages={1,len(raw)}
        for hit in hits:
            pages.update(p for p in [hit-1,hit,hit+1] if 1<=p<=len(raw))
        selected.append(dict(announcement_id=d['announcement_id'],source_file=d['source_file'],
            source_sha256=d['source_sha256'],total_pages=len(raw),matched_pages=hits,review_pages=sorted(pages)))
    assert selected==review['unique_documents']
    assert total==review['total_pdf_pages']==147 and sum(len(d['review_pages']) for d in selected)==review['selected_review_pages']==66
    result=dict(status='PASS_COLLECTION_AND_FROZEN_PAGE_SELECTION',exact_documents=2,pdf_pages_reextracted=147,
        selected_review_pages=66,other_pages_not_human_reviewed=81,new_requests=len(requests),
        new_pdf_responses=sum(r.get('is_pdf',False) for r in requests),new_market_replay=False,qualified_win_rate=None)
    with (PUB/'collection_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':run()
