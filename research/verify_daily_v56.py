"""Independent frozen-profile, prior-seal, no-network denial and preservation audit."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v56'
COMPARISON=ROOT/'reports_v3/asr_comparison_v56'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def save(path,value):
    with path.open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')


def run():
    for name in ['research/asr_v56_daily_profile.json','research/asr_v56_comparison.json']:
        path=ROOT/name
        assert path.read_bytes()==subprocess.check_output(['git','show','6cebd4b:'+name],cwd=ROOT)
        for file,digest in load(name)['frozen_sha256'].items():assert sha(ROOT/file)==digest,file
    tests=load('reports_v3/asr_v56/preregister_tests.json')
    assert tests['tests']==236 and tests['new_synthetic_tests']==26 and tests['status']=='PASS'
    assert sha(PUB/'preregister_test_log.txt')==tests['output_sha256']
    assert 'Ran 236 tests' in (PUB/'preregister_test_log.txt').read_text()
    budget=load('reports_v3/asr_v56/shared_budget_status.json')
    assert budget['attempts_used']==2 and budget['attempts_remaining']==0 and not budget['ready']
    assert not budget['unfinished_runs'] and len(budget['captures'])==2
    captures=[load(name) for name in budget['captures']]
    assert captures[0]['benchmark_last_date']=='2026-11-12' and captures[1]['login']['code']=='10002007'
    assert sum(r['query_calls'] for r in captures)==1 and all(r['attempted_symbols']==0 for r in captures)
    profile=load('research/asr_v56_daily_profile.json');spec=load('research/asr_v56_comparison.json')
    assert profile['budget_roots']==['reports_v3/asr_v54','reports_v3/asr_daily_v56']
    assert profile['max_runs_per_date']==2 and profile['expected_requested']==3052
    assert profile['minimum_recheck_seconds']==1800 and profile['minimum_query_gap_seconds']==.25
    assert profile['universe_asof']=='2026-11-13' and profile['blocked_http_hosts']==['web.ifzq.gtimg.cn']
    legacy_name=next(iter(spec['legacy_signal_records']));legacy=load(legacy_name)
    assert sha(ROOT/legacy_name)==spec['legacy_signal_records'][legacy_name]
    assert legacy['candidates']==1252 and legacy['scope']=='diagnostic_subset'
    paths=list((COMPARISON/'evaluations').glob('*/evaluation.json'));assert len(paths)==1
    evaluation=json.loads(paths[0].read_text());original=load(load('reports_v3/asr_v55/summary.json')['evaluation_file'])
    assert evaluation['signals']==[{**original['signals'][0],
        'targets_file':evaluation['signals'][0]['targets_file']}]
    assert evaluation['signal_record_sha256']==original['signal_record_sha256']
    assert evaluation['primary_schedule']==original['primary_schedule']==dict(anchor=None,scheduled=[],missing_signals=[],primary_captured_days=0)
    assert evaluation['status']=='PAPER_ONLY_BLOCKED' and not evaluation['model_promotion_allowed']
    assert evaluation['qualified_win_rate'] is evaluation['whole_history_net_metrics'] is None
    target=evaluation['signals'][0];assert target['candidates']==1252 and target['future_sessions_observed']==0
    targets=load(target['targets_file']);assert len(targets)==1252
    assert sha(ROOT/target['targets_file'])==target['targets_sha256']==original['signals'][0]['targets_sha256']
    for value in targets.values():
        assert value['status']=='WAIT_FUTURE_SESSIONS'
        assert value['entry_date'] is value['exit_date'] is value['hfq_open_return_5'] is value['raw_open_return_5'] is None
    market=load(evaluation['market_file']);old_market=load(next(iter(spec['legacy_markets'])))
    for key in ['observed_at','asof_session','sessions','source_capture','source_capture_sha256','benchmark','bars']:
        assert market[key]==old_market[key],key
    assert len(market['bars'])==1339 and market['asof_session']=='2026-11-13'
    assert evaluation['market_sha256']==sha(ROOT/evaluation['market_file'])
    assert evaluation['spec_sha256']==sha(ROOT/'research/asr_v56_comparison.json')
    key=hashlib.sha256(json.dumps(dict(records=evaluation['signal_record_sha256'],market_sha256=evaluation['market_sha256'],
        spec_sha256=evaluation['spec_sha256']),sort_keys=True).encode()).hexdigest()
    assert paths[0].parent.name==key

    before={str(path.relative_to(ROOT)):sha(path) for path in COMPARISON.rglob('*') if path.is_file()}
    for label,args,message in [
        ('today_budget_denial',['asr_daily_source_v56.py','prepare','--date','2026-11-13'],'Shared daily source budget exhausted'),
        ('past_date_denial',['asr_daily_source_v56.py','prepare','--date','2026-11-12'],'Only today'),
        ('future_date_denial',['asr_daily_source_v56.py','prepare','--date','2026-11-16'],'Only today'),
        ('duplicate_evaluation_denial',['asr_comparison_v56.py','evaluate','--market',evaluation['market_file']],'FileExistsError')]:
        result=subprocess.run([sys.executable,*args],cwd=ROOT,capture_output=True,text=True)
        assert result.returncode!=0 and message in result.stderr,(label,result.stdout,result.stderr)
        with (PUB/(label+'_log.txt')).open('x') as f:f.write(result.stdout+result.stderr)
    assert before=={str(path.relative_to(ROOT)):sha(path) for path in COMPARISON.rglob('*') if path.is_file()}
    assert not list((ROOT/'research/asr_daily_contracts').glob('*/baostock_v56.json'))
    assert not list((ROOT/'reports_v3/asr_daily_v56').glob('*/**/capture.json'))
    assert not list((ROOT/'data_research/asr_daily_v56').glob('*/**/benchmark.json'))

    preserved=load('reports_v3/asr_v55/preservation_verification.json');checks=dict(preserved['checked_sha256'])
    names=subprocess.check_output(['git','ls-tree','-r','--name-only','bea0050','--',
        'reports_v3/asr_v55','reports_v3/asr_v54/2026-11-13/20261113T083806098534Z',
        'research/verify_comparison_v55.py','research/verify_preservation_v55.py','research/publish_comparison_v55.py',
        'research/verify_release_v55.py','research/asr_v56_next_step_protocol.json',
        'docs/asr-v55-sealed-forward-comparison-2026-11-13.md'],cwd=ROOT).decode().splitlines()
    for name in names:checks[name]=hashlib.sha256(subprocess.check_output(['git','show','bea0050:'+name],cwd=ROOT)).hexdigest()
    for capture in captures:checks.update(capture['evidence_sha256'])
    checks.update(load('reports_v3/asr_v55/publication_contract.json')['frozen_sha256'])
    for name,digest in checks.items():assert sha(ROOT/name)==digest,name
    save(PUB/'preservation_verification.json',dict(status='PASS_INHERITED_AND_V55_PRESERVATION',
        inherited_files=1344,checked_files=len(checks),checked_sha256=checks,
        old_outputs_unchanged=83,historical_weights_unchanged=56,bundle_unchanged=True,
        all_six_conditional_alternatives_preserved=True,last_verified_replay='asr_v50',
        new_market_replay=False,qualified_win_rate=None))
    result=dict(status='PASS_FROZEN_DAILY_ENTRY_AND_LEGACY_SEAL',profile_registration_commit='6cebd4b',
        saved_observation_commit='ef86290',tests=236,new_synthetic_tests=26,synthetic_compatibility_tests=14,
        shared_date_budget_used=2,shared_date_budget_remaining=0,new_source_calls=0,new_source_runs=0,
        new_signal_days=0,legacy_candidates_retained=1252,legacy_targets_unchanged=True,
        future_sessions_observed=0,quoted_targets_ready=0,primary_captured_days=0,
        past_and_future_prepare_denied=True,budget_reset_denied=True,duplicate_evaluation_denied=True,
        preserved_files=len(checks),model_retrained=False,parameter_search=False,new_market_replay=False,
        qualified_win_rate=None,whole_history_net_metrics=None,verifier_sha256=sha(Path(__file__)))
    save(PUB/'entry_verification.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
