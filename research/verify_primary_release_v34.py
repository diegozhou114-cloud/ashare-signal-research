"""Check published state, links and unchanged frozen artifacts before push."""
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_primary_repair_v34 import prepare_overlay


def digest(path):return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
def saved(path):return json.loads((ROOT/path).read_bytes())


def verify():
    base='b396ba25c44088a3cbaf080f9da78855844c3691';freeze='e2d0b40'
    state=['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md','reports_v3/validation.json']
    before=json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT))
    after=saved('reports_v3/validation.json')
    for key,value in before.items():
        if key!='latest_research':assert after[key]==value,key
    assert after['latest_research']=='asr_v34_primary_repair'
    assert after['prior_latest_research_before_v34']==before['latest_research']
    for p in state[:3]:
        old=subprocess.check_output(['git','show',base+':'+p],cwd=ROOT).decode()
        title,body=old.split('\n',1);new=(ROOT/p).read_text()
        assert new.startswith(title+'\n') and new.endswith(body.lstrip('\n')),p
        assert 'asr v34' in new.split(body.lstrip('\n'))[0]
    progress,(events,rows,queue,summary),deltas=prepare_overlay()
    for name,actual in [('term_review_progress.json',progress),('event_gaps.json',events),('repair_queue.json',queue),('summary.json',summary),('gap_changes.json',deltas)]:
        assert saved('reports_v3/asr_v34/'+name)==actual,name
    with (ROOT/'reports_v3/asr_v34/association_gaps.csv').open(newline='') as f:export=list(csv.DictReader(f))
    expected=[{k:json.dumps(v,ensure_ascii=False) if isinstance(v,list) else '' if v is None else str(v) for k,v in r.items()} for r in rows]
    assert export==expected
    audit=saved('reports_v3/asr_v34/verification.json')
    assert audit['status']=='PASS_INDEPENDENT_RECOMPUTATION'
    assert audit['source_script_sha256']==digest('research/verify_primary_repair_v34.py')
    initial=(ROOT/'reports_v3/asr_v34/initial_auditor.py').read_bytes()
    assert initial==subprocess.check_output(['git','show',freeze+':research/verify_primary_repair_v34.py'],cwd=ROOT)
    report=ROOT/'docs/asr-v34-primary-repair-2026-11-11.md';links=[]
    for url in re.findall(r'\]\(([^)]+)\)',report.read_text()):
        if url.startswith('https://'):continue
        target=(report.parent/url.split('#')[0]).resolve();assert target.is_file(),url;links.append(url)
    old_paths=set(subprocess.check_output(['git','ls-tree','-r','--name-only',base],cwd=ROOT).decode().splitlines())
    changed=set(subprocess.check_output(['git','diff','--name-only',base],cwd=ROOT).decode().splitlines())
    assert not (changed & old_paths)-set(state),sorted((changed & old_paths)-set(state))
    result=dict(status='PASS_RELEASE_CONSISTENCY',base_release_commit=base,result_freeze_commit=freeze,
        previous_validation_sections_preserved=True,previous_markdown_bodies_preserved=True,
        exported_results_match_publisher=True,current_auditor_matches_success_receipt=True,initial_auditor_snapshot_preserved=True,
        report_local_links_verified=len(links),unexpected_tracked_old_paths_changed=[],
        report_sha256=digest(str(report.relative_to(ROOT))),verification_sha256=digest('reports_v3/asr_v34/verification.json'),
        required_state_sha256={p:digest(p) for p in state},qualified_win_rate=None,new_market_backtest=False)
    with (ROOT/'reports_v3/asr_v34/release_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':verify()
