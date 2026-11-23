"""Verify committed v54 publication without claiming a full source or model validation."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v54'
REPORT='docs/asr-v54-source-circuit-and-clock-gate-2026-11-13.md'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def saved(name):return json.loads((ROOT/name).read_text())


def run(commit):
    contract=saved('reports_v3/asr_v54/publication_contract.json')
    for name in contract['publication_files']:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    for name,digest in contract['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    summary=saved('reports_v3/asr_v54/summary.json');verified=saved('reports_v3/asr_v54/capture_verification.json')
    prior=saved('reports_v3/asr_v53/summary.json')
    assert summary['status']=='PAPER_ONLY_BLOCKED' and summary['capital_cny']==200000 and summary['short_term_cap_fraction']==1
    assert summary['waf_responses_audited']==3435 and summary['blocked_host_new_requests']==0
    assert summary['new_history_queries']==1 and summary['http_clock_requests']==1
    assert summary['attempted_stock_symbols']==summary['stock_source_failures']==0
    assert summary['requested_candidates']==summary['unattempted_stock_symbols']==3052
    assert summary['benchmark_latest_date']=='2026-11-12'
    assert summary['earliest_next_run_at']==verified['earliest_next_run_at'] and summary['same_date_attempts_remaining']==1
    for key in ['preflight_ready','full_pool_capture_complete','new_rankings_generated','source_complete_branch_actually_executed',
                'future_returns_observed','model_retrained','parameter_search','new_market_replay','strict_pit_qualified','actual_broker_reconciled','old_outputs_modified']:
        assert summary[key] is False,key
    for key in ['qualified_win_rate','whole_history_net_metrics','probabilities','weighted_result','global_return_bounds']:
        assert summary[key] is None,key
    assert summary['last_verified_replay']=='asr_v50' and summary['last_verified_accounts']==18
    assert summary['last_verified_groups']==prior['last_verified_groups']
    assert summary['last_verified_account_progress']==prior['last_verified_account_progress']
    assert summary['tests']==182 and summary['preserved_file_count']==1321
    for name,digest in summary['input_sha256'].items():assert sha(ROOT/name)==digest,name
    preserved=saved('reports_v3/asr_v54/preservation_verification.json')
    for name,digest in preserved['checked_sha256'].items():assert sha(ROOT/name)==digest,name
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show','b4112d8:'+name],cwd=ROOT).decode()
        assert (ROOT/name).read_text().endswith(before.split('\n\n',1)[1]),name
    before=subprocess.check_output(['git','show','b4112d8:README.md'],cwd=ROOT).decode()
    assert (ROOT/'README.md').read_text().endswith(before[before.index('## 历史v10'):])
    old=json.loads(subprocess.check_output(['git','show','b4112d8:reports_v3/validation.json'],cwd=ROOT))
    validation=saved('reports_v3/validation.json')
    assert all(validation[k]==value for k,value in old.items() if k!='latest_research')
    assert validation['prior_latest_research_before_v54']==old['latest_research']
    assert validation[validation['latest_research']]==summary
    next_step=saved('research/asr_v55_next_step_protocol.json')
    assert next_step['registered_only'] and not next_step['new_source_collected'] and not next_step['new_market_replay']
    assert next_step['prior_summary_sha256']==sha(PUB/'summary.json')
    assert next_step['earliest_same_date_recheck_at']==verified['earliest_next_run_at']
    links=0
    for name in [REPORT,'README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        raw=(ROOT/name).read_text();current=raw if name==REPORT else raw.split('## ',2)[1]
        for target in re.findall(r'\]\(([^)]+)\)',current):
            if '://' in target or target.startswith('#'):continue
            assert (ROOT/name).parent.joinpath(target.split('#')[0]).exists(),(name,target)
            links+=1
    result=dict(status='PASS_PUBLICATION_SCOPE_AND_HISTORY',publication_commit=commit,
        publication_files=len(contract['publication_files']),frozen_files=len(contract['frozen_sha256']),
        historical_files_preserved=1321,links_checked=links,tests=182,new_rankings_generated=False,
        full_pool_capture_complete=False,new_market_replay=False,qualified_win_rate=None,whole_history_net_metrics=None,
        verifier_sha256=sha(Path(__file__)))
    with (PUB/'release_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run(sys.argv[1])
