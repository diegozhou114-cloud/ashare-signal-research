"""Check published daily-entry claims against frozen code and real local invocations."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v56'
REPORT='docs/asr-v56-daily-source-and-comparison-2026-11-13.md'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def old(name):return subprocess.check_output(['git','show','bea0050:'+name],cwd=ROOT)


def run(commit):
    contract=load('reports_v3/asr_v56/publication_contract.json')
    for name in contract['publication_files']:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    for name,digest in contract['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    summary=load('reports_v3/asr_v56/summary.json');verified=load('reports_v3/asr_v56/entry_verification.json')
    preserved=load('reports_v3/asr_v56/preservation_verification.json');prior=load('reports_v3/asr_v55/summary.json')
    assert summary['status']=='PAPER_ONLY_BLOCKED' and summary['capital_cny']==200000 and summary['short_term_cap_fraction']==1
    assert summary['tests']==236 and summary['new_synthetic_tests']==26 and summary['old_rules_compatibility_tests']==14
    assert summary['new_source_calls']==summary['new_source_runs']==summary['new_signal_days']==0
    assert summary['same_date_source_runs']==2 and summary['same_date_attempts_remaining']==0
    assert summary['legacy_signal_days']==1 and summary['legacy_candidates_retained']==1252
    assert summary['primary_captured_days']==summary['future_sessions_observed']==summary['quoted_targets_ready']==0
    assert summary['requested_fixed_cohort']==3052 and summary['universe_asof']=='2026-11-13'
    assert summary['full_current_exchange_universe'] is False
    assert summary['preserved_file_count']==verified['preserved_files']==preserved['checked_files']==1382
    for key in ['legacy_targets_unchanged','shared_source_budget_verified','contract_commit_and_date_guards_verified',
                'duplicate_evaluation_denied','synthetic_complete_capture_and_real_frozen_models_verified']:
        assert summary[key] is True,key
    for key in ['new_rankings_generated','full_pool_capture_complete','real_complete_capture_branch_verified',
                'future_returns_observed','new_market_replay','model_retrained','parameter_search','strict_pit_qualified',
                'actual_broker_reconciled','old_outputs_modified','model_promotion_allowed']:
        assert summary[key] is False,key
    for key in ['qualified_win_rate','whole_history_net_metrics','probabilities','weighted_result','global_return_bounds']:
        assert summary[key] is None,key
    for key in ['last_verified_replay','last_verified_groups','last_verified_account_progress']:
        assert summary[key]==prior[key],key
    assert summary['last_verified_accounts']==18 and summary['all_six_conditional_alternatives_preserved']
    for group in [summary['input_sha256'],preserved['checked_sha256']]:
        for name,digest in group.items():assert sha(ROOT/name)==digest,name
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        assert (ROOT/name).read_text().endswith(old(name).decode().split('\n\n',1)[1]),name
    previous=old('README.md').decode()
    assert (ROOT/'README.md').read_text().endswith(previous[previous.index('## 历史v10'):])
    previous=json.loads(old('reports_v3/validation.json'));current=load('reports_v3/validation.json')
    assert all(current[k]==v for k,v in previous.items() if k!='latest_research')
    assert current['prior_latest_research_before_v56']==previous['latest_research'] and current[current['latest_research']]==summary
    next_step=load('research/asr_v57_next_step_protocol.json')
    assert next_step['registered_only'] and next_step['prior_summary_sha256']==sha(PUB/'summary.json')
    assert next_step['november13_source_attempts_remaining']==0 and not next_step['new_source_collected']
    assert not list((ROOT/'research/asr_daily_contracts').glob('*/baostock_v56.json'))
    assert not list((ROOT/'reports_v3/asr_daily_v56').glob('*/**/capture.json'))
    links=0
    for name in [REPORT,'README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        raw=(ROOT/name).read_text();section=raw if name==REPORT else raw.split('## ',2)[1]
        for target in re.findall(r'\]\(([^)]+)\)',section):
            if '://' in target or target.startswith('#'):continue
            assert (ROOT/name).parent.joinpath(target.split('#')[0]).exists(),(name,target)
            links+=1
    result=dict(status='PASS_DAILY_ENTRY_PUBLICATION_AND_HISTORY',publication_commit=commit,
        publication_files=len(contract['publication_files']),frozen_files=len(contract['frozen_sha256']),
        tests=236,new_synthetic_tests=26,compatibility_tests=14,historical_files_preserved=1382,links_checked=links,
        new_source_calls=0,new_signal_days=0,primary_captured_days=0,quoted_targets_ready=0,
        real_complete_capture_branch_verified=False,new_market_replay=False,model_retrained=False,
        qualified_win_rate=None,whole_history_net_metrics=None,verifier_sha256=sha(Path(__file__)))
    with (PUB/'release_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run(sys.argv[1])
