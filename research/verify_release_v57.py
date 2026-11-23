"""Verify committed method publication and unchanged older model evidence."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v57'
REPORT='docs/asr-v57-paired-cohort-statistics-2026-11-13.md'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def prior(name):return subprocess.check_output(['git','show','188df29:'+name],cwd=ROOT)


def run(commit):
    contract=load('reports_v3/asr_v57/publication_contract.json')
    for name in contract['publication_files']:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    for name,digest in contract['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    summary=load('reports_v3/asr_v57/summary.json');verified=load('reports_v3/asr_v57/method_verification.json')
    preserved=load('reports_v3/asr_v57/preservation_verification.json');old=load('reports_v3/asr_v56/summary.json')
    assert summary['status']=='PAPER_ONLY_BLOCKED' and summary['capital_cny']==200000 and summary['short_term_cap_fraction']==1
    assert summary['method_registration_commit']=='d5953d4' and summary['tests']==259 and summary['new_synthetic_tests']==23
    assert summary['preserved_file_count']==verified['preserved_files']==preserved['checked_files']==1417
    assert summary['literature_http_requests']==6 and summary['rejected_challenge_responses']==1
    for key in ['market_data_requests','new_source_runs','new_signal_days','primary_cohorts','mature_primary_cohorts',
                'quoted_targets_ready','november13_source_attempts_remaining']:assert summary[key]==0,key
    assert summary['requested_fixed_cohort']==3052 and summary['legacy_diagnostic_candidates']==1252
    for key in ['full_current_exchange_universe','aggregate_primary_means_computed','market_hac_standard_errors_computed',
                'significance_claim','model_promotion_allowed','full_pool_capture_complete','new_rankings_generated',
                'future_returns_observed','new_market_replay','model_retrained','parameter_search','strict_pit_qualified',
                'actual_broker_reconciled','old_outputs_modified']:assert summary[key] is False,key
    for key in ['qualified_win_rate','whole_history_net_metrics','probabilities','weighted_result','global_return_bounds']:
        assert summary[key] is None,key
    assert summary['numeric_hac_lags_independently_verified']==5 and summary['duplicate_summary_denied'] and summary['source_budget_unchanged']
    for key in ['last_verified_replay','last_verified_groups','last_verified_account_progress']:assert summary[key]==old[key],key
    assert summary['last_verified_accounts']==18 and summary['all_six_conditional_alternatives_preserved']
    for group in [summary['input_sha256'],preserved['checked_sha256']]:
        for name,digest in group.items():assert sha(ROOT/name)==digest,name
    output=load(summary['statistics_output']);assert len(output['snapshots'])==1
    assert output['snapshots'][0]['primary_anchor'] is None and output['snapshots'][0]['primary_cohorts']==[]
    assert output['snapshots'][0]['primary_statistics']['hac_main'] is None
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        assert (ROOT/name).read_text().endswith(prior(name).decode().split('\n\n',1)[1]),name
    before=prior('README.md').decode()
    assert (ROOT/'README.md').read_text().endswith(before[before.index('## 历史v10'):])
    before=json.loads(prior('reports_v3/validation.json'));current=load('reports_v3/validation.json')
    assert all(current[key]==value for key,value in before.items() if key!='latest_research')
    assert current['prior_latest_research_before_v57']==before['latest_research'] and current[current['latest_research']]==summary
    protocol=load('research/asr_v58_next_step_protocol.json')
    assert protocol['registered_only'] and protocol['prior_summary_sha256']==sha(PUB/'summary.json')
    assert protocol['november13_source_attempts_remaining']==0 and not protocol['new_source_collected']
    links=0
    for name in [REPORT,'README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        raw=(ROOT/name).read_text();section=raw if name==REPORT else raw.split('## ',2)[1]
        for target in re.findall(r'\]\(([^)]+)\)',section):
            if '://' in target or target.startswith('#'):continue
            assert (ROOT/name).parent.joinpath(target.split('#')[0]).exists(),(name,target)
            links+=1
    result=dict(status='PASS_COHORT_METHOD_PUBLICATION_AND_HISTORY',publication_commit=commit,
        publication_files=len(contract['publication_files']),frozen_files=len(contract['frozen_sha256']),
        tests=259,new_synthetic_tests=23,historical_files_preserved=1417,links_checked=links,
        market_data_requests=0,new_signal_days=0,primary_cohorts=0,mature_primary_cohorts=0,
        new_market_replay=False,model_retrained=False,qualified_win_rate=None,whole_history_net_metrics=None,
        verifier_sha256=sha(Path(__file__)))
    with (PUB/'release_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run(sys.argv[1])
