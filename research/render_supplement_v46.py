"""Render15 new frozen target pages;reuse13 previously reviewed page images."""
from concurrent.futures import ThreadPoolExecutor,as_completed
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v46/supplement'
OUT=ROOT/'data_research/asr_v46/supplement/render'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    name='research/asr_v46_supplement_pages.json'
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show','9fe7f3c:'+name],cwd=ROOT)
    spec=json.loads((ROOT/name).read_text());docs=json.loads((PUB/'documents.json').read_text())
    assert sha(PUB/'documents.json')==spec['source_documents_sha256']
    prior=json.loads((ROOT/spec['reused_prior_visual_manifest']).read_text())
    assert sha(ROOT/spec['reused_prior_visual_manifest'])==spec['reused_prior_visual_manifest_sha256']
    assert not (PUB/'render_manifest.json').exists()
    OUT.mkdir(parents=True,exist_ok=True);rows=[];jobs=[]
    for d in docs:
        assert sha(ROOT/d['source_file'])==d['source_sha256']
        for page in spec['pages'][d['announcement_id']]:
            if d['reused_prior_source']:
                r=next(r for r in prior if r['announcement_id']==d['announcement_id'] and r['page']==page)
                assert r['source_sha256']==d['source_sha256'] and sha(ROOT/r['file'])==r['sha256']
                rows.append(r|dict(reused_prior_review=True,new_render=False,prior_visual_manifest=spec['reused_prior_visual_manifest']))
            else:jobs.append((d,page))

    def render(job):
        d,page=job;ident=d['announcement_id'];prefix=OUT/f'{ident}-{page}'
        p=Path(str(prefix)+'.png')
        subprocess.run(['pdftoppm','-f',str(page),'-l',str(page),'-singlefile','-scale-to','1400','-png',str(ROOT/d['source_file']),str(prefix)],check=True,capture_output=True,timeout=120)
        return dict(announcement_id=ident,page=page,file=str(p.relative_to(ROOT)),sha256=sha(p),
                    source_sha256=d['source_sha256'],visually_reviewed=False,reused_prior_review=False,new_render=True)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for f in as_completed([pool.submit(render,j) for j in jobs]):rows.append(f.result())
    rows.sort(key=lambda r:(r['announcement_id'],r['page']))
    assert len(rows)==28 and sum(r['new_render'] for r in rows)==15
    with (PUB/'render_manifest.json').open('x') as f:json.dump(dict(pages=rows,new_rendered_pages=15,reused_prior_pages=13,new_visual_review_complete=False),f,indent=2);f.write('\n')
    print('RENDERED15 new pages;REUSED13 prior reviewed pages;new review pending')


if __name__=='__main__':run()
