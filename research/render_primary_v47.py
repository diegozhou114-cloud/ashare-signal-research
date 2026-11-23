"""Render new registered sources; verify exact prior PDF and PNG review reuse."""
import json
from concurrent.futures import ThreadPoolExecutor
import subprocess

import render_primary_v43 as renderer

ROOT=renderer.ROOT
PUB=ROOT/'reports_v3/asr_v47'
renderer.OUT=ROOT/'data_research/asr_v47/render'


def run():
    name='research/asr_v47_source_review_plan.json'
    assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show','HEAD:'+name],cwd=ROOT)
    plan=json.loads((ROOT/name).read_text())
    for p,h in plan['input_sha256'].items():assert renderer.sha(ROOT/p)==h,p
    docs=json.loads((PUB/'documents.json').read_text())
    prior=json.loads((ROOT/'reports_v3/asr_v46/visual_manifest.json').read_text())
    reuse={r['announcement_id']:r for r in plan['reused_documents']}
    renderer.OUT.mkdir(parents=True,exist_ok=True)
    rows=[]
    for d in docs:
        if d['announcement_id'] not in reuse:continue
        assert renderer.sha(ROOT/d['source_file'])==d['source_sha256']==reuse[d['announcement_id']]['source_sha256']
        old=[r for r in prior if r['announcement_id']==d['announcement_id']]
        assert len(old)==len(d['pages'])
        for r in old:
            assert r['visually_reviewed'] and renderer.sha(ROOT/r['file'])==r['sha256']
            rows.append(dict(r,review_reused=True,new_visual_review=False,prior_visual_manifest='reports_v3/asr_v46/visual_manifest.json'))
    new=[d for d in docs if d['announcement_id'] not in reuse]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for result in pool.map(renderer.render,new):
            rows += [dict(r,review_reused=False,new_visual_review=False) for r in result]
            print('RENDERED',result[0]['announcement_id'],len(result),flush=True)
    rows.sort(key=lambda r:(r['announcement_id'],r['page']))
    assert len(rows)==plan['pages'] and sum(r['review_reused'] for r in rows)==plan['exact_prior_review_pages']
    with (PUB/'render_manifest.json').open('x') as f:
        json.dump(dict(pages=rows,new_rendered_pages=len(rows)-sum(r['review_reused'] for r in rows),reused_pages=sum(r['review_reused'] for r in rows),visually_reviewed=False),f,indent=2);f.write('\n')


if __name__=='__main__':run()
