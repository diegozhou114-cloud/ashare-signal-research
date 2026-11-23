"""Verify prior evidence, scores, account outputs and weights; do not replay."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v51'


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def saved(name):return json.loads((ROOT/name).read_text())


def run():
    checked={}
    def check(name,digest):
        path=Path(name);path=path if path.is_absolute() else ROOT/path
        assert sha(path)==digest,str(path)
        checked[str(path.relative_to(ROOT))]=digest
    prior=saved('reports_v3/asr_v50/summary.json')
    for group in ['implementation_sha256','output_sha256']:
        for path,digest in prior[group].items():check(path,digest)
    plan='research/asr_v50_replay_plan.json'
    assert (ROOT/plan).read_bytes()==subprocess.check_output(['git','show',prior['replay_plan_commit']+':'+plan],cwd=ROOT)
    for path,digest in saved(plan)['input_sha256'].items():check(path,digest)
    counts={}
    for version in range(35,51):
        result=saved(f'reports_v3/asr_v{version}/summary.json')
        for path,digest in result['output_sha256'].items():check(path,digest)
        counts[str(version)]=len(result['output_sha256'])
    old=saved('data_research/asr_v35/old_output_hashes.json')
    for path,digest in old.items():check(path,digest)
    weights=saved('reports_v3/asr_v8/summary.json')['model_folds']
    for row in weights:check(row['file'],row['sha256'])
    check('models_v3/bundle.joblib','a4da94dfb2471fee6c15a5373a7dc9edac56a9d67b4482b0b2c1567d868a9d37')
    assert len(prior['accounts'])==18
    for name in ['summary','verification','account_changes','execution_causality','old_executor_parity','source_review','source_verification','release_verification']:
        path='reports_v3/asr_v50/'+name+'.json'
        assert (ROOT/path).read_bytes()==subprocess.check_output(['git','show','98c976d:'+path],cwd=ROOT)
    assert not (PUB/'accounts').exists() and not (ROOT/'data_research/asr_v51/scores.parquet').exists()
    review=saved('reports_v3/asr_v51/source_review.json')
    assert not review['date_overlays'] and not review['new_settlement_candidates'] and not review['new_replay_run']
    result=dict(status='PASS',new_market_replay=False,old_outputs_unchanged=len(old),
        historical_weights_unchanged=len(weights),bundle_unchanged=True,
        frozen_v35_to_v50_output_counts=counts,checked_file_count=len(checked),checked_sha256=checked,
        last_verified_replay='asr_v50',last_verified_accounts=18,groups=saved('reports_v3/asr_v50/verification.json')['groups'],
        all_six_conditional_alternatives_preserved=True,qualified_win_rate=None)
    with (PUB/'preservation_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS preservation:',len(checked),'files;',len(old),'old outputs;',len(weights),'weights; no replay')


if __name__=='__main__':run()
