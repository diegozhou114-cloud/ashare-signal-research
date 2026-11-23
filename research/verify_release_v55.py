"""Check the committed v55 publication against actual evidence and prior history."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v55'
REPORT='docs/asr-v55-sealed-forward-comparison-2026-11-13.md'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def old(name):return subprocess.check_output(['git','show','1ac41ad:'+name],cwd=ROOT)


def run(commit):
    contract=load('reports_v3/asr_v55/publication_contract.json')
    for name in contract['publication_files']:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    for name,digest in contract['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    summary=load('reports_v3/asr_v55/summary.json')
    comparison=load('reports_v3/asr_v55/comparison_verification.json')
    preserved=load('reports_v3/asr_v55/preservation_verification.json')
    prior=load('reports_v3/asr_v54/summary.json')
    assert summary['status']=='PAPER_ONLY_BLOCKED' and summary['capital_cny']==200000 and summary['short_term_cap_fraction']==1
    assert summary['tests']==comparison['tests']==196 and summary['new_synthetic_tests']==14
    assert summary['sealed_candidates']==comparison['candidates']==1252 and summary['signal_exchange']=='sh_only'
    assert summary['observation_source_symbols']==1339 and summary['shared_features']==66
    assert summary['primary_captured_days']==summary['future_sessions_observed']==summary['quoted_targets_ready']==0
    assert summary['same_date_source_runs']==2 and summary['same_date_attempts_remaining']==0
    assert summary['second_check_login_code']=='10002007'
    assert summary['second_check_history_queries']==summary['second_check_attempted_stock_symbols']==summary['second_check_stock_source_failures']==0
    assert summary['second_check_unattempted_stock_symbols']==summary['requested_candidates']==3052
    assert summary['blocked_host_new_requests']==0 and summary['second_check_http_clock_requests']==1
    assert summary['preserved_file_count']==preserved['checked_files']==1344
    assert summary['duplicate_evaluation_blocked'] and summary['source_budget_guard_verified']
    for key in ['full_pool_capture_complete','new_rankings_generated','future_returns_observed','new_market_replay',
                'model_retrained','parameter_search','strict_pit_qualified','actual_broker_reconciled','old_outputs_modified','model_promotion_allowed']:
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
    assert current['prior_latest_research_before_v55']==previous['latest_research']
    assert current[current['latest_research']]==summary
    protocol=load('research/asr_v56_next_step_protocol.json')
    assert protocol['registered_only'] and protocol['same_date_attempts_remaining']==0
    assert protocol['prior_summary_sha256']==sha(PUB/'summary.json')
    assert protocol['new_source_collected'] is protocol['new_market_replay'] is False
    links=0
    for name in [REPORT,'README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        raw=(ROOT/name).read_text();section=raw if name==REPORT else raw.split('## ',2)[1]
        for target in re.findall(r'\]\(([^)]+)\)',section):
            if '://' in target or target.startswith('#'):continue
            assert (ROOT/name).parent.joinpath(target.split('#')[0]).exists(),(name,target)
            links+=1
    result=dict(status='PASS_SEALED_COMPARISON_PUBLICATION',publication_commit=commit,
        publication_files=len(contract['publication_files']),frozen_files=len(contract['frozen_sha256']),
        historical_files_preserved=1344,links_checked=links,tests=196,sealed_candidates=1252,
        primary_captured_days=0,quoted_targets_ready=0,source_attempts_remaining=0,
        new_market_replay=False,model_retrained=False,qualified_win_rate=None,whole_history_net_metrics=None,
        verifier_sha256=sha(Path(__file__)))
    with (PUB/'release_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run(sys.argv[1])
