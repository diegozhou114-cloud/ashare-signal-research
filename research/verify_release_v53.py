"""Verify committed publication and preserve the full-pool/subset distinction."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v53'
REPORT='docs/asr-v53-prospective-data-capture-2026-11-13.md'


def saved(name):return json.loads((ROOT/name).read_text())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def run(commit):
    contract=saved('reports_v3/asr_v53/publication_contract.json')
    for name in contract['publication_files']:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    for name,digest in contract['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    summary=saved('reports_v3/asr_v53/summary.json')
    diagnostic=saved('reports_v3/asr_v53/diagnostic_forward/2026-11-13/capture.json')
    audit=saved('reports_v3/asr_v53/tencent_capture_verification.json')
    assert summary['status']=='PAPER_ONLY_BLOCKED'
    assert summary['capital_cny']==200000 and summary['short_term_cap_fraction']==1
    assert summary['tests']==173 and summary['preserved_file_count']==1278
    assert summary['qualified_win_rate'] is None and summary['whole_history_net_metrics'] is None
    assert summary['full_pool_capture_complete'] is False and summary['counts_as_primary_complete_cohort'] is False
    assert not summary['future_returns_observed'] and not summary['model_retrained'] and not summary['parameter_search']
    assert not summary['new_market_replay'] and summary['last_verified_replay']=='asr_v50'
    assert summary['last_verified_accounts']==18
    assert diagnostic['scope']=='SOURCE_AVAILABLE_SUBSET_DIAGNOSTIC'
    assert summary['common_feature_candidates']==diagnostic['feature_eligible']==audit['feature_eligible']
    assert summary['top20_overlap_count']==diagnostic['top20_overlap_count']==audit['top20_overlap_count']
    assert audit['all_eligible_features_recomputed'] and audit['both_rankings_recomputed']
    for record in diagnostic['rankings'].values():
        assert record['common_input_sha256']==diagnostic['common_input']['sha256']
        assert sha(ROOT/record['file'])==record['sha256']
    prior=saved('reports_v3/asr_v52/summary.json')
    assert summary['last_verified_groups']==prior['last_verified_groups']
    assert summary['last_verified_account_progress']==prior['last_verified_account_progress']
    preserved=saved('reports_v3/asr_v53/preservation_verification.json')
    for name,digest in preserved['checked_sha256'].items():assert sha(ROOT/name)==digest,name
    for name,digest in summary['input_sha256'].items():assert sha(ROOT/name)==digest,name
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show','5293d2d:'+name],cwd=ROOT).decode()
        assert (ROOT/name).read_text().endswith(before.split('\n\n',1)[1]),name
    before=subprocess.check_output(['git','show','5293d2d:README.md'],cwd=ROOT).decode()
    assert (ROOT/'README.md').read_text().endswith(before[before.index('## 历史v10'):])
    old=json.loads(subprocess.check_output(['git','show','5293d2d:reports_v3/validation.json'],cwd=ROOT))
    validation=saved('reports_v3/validation.json')
    assert all(validation[k]==value for k,value in old.items() if k!='latest_research')
    assert validation['prior_latest_research_before_v53']==old['latest_research']
    assert validation[validation['latest_research']]==summary
    next_step=saved('research/asr_v54_next_step_protocol.json')
    assert next_step['registered_only'] and not next_step['new_source_collected']
    assert next_step['prior_summary_sha256']==sha(PUB/'summary.json')
    links=0
    for name in [REPORT,'README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        raw=(ROOT/name).read_text()
        current=raw if name==REPORT else raw.split('## ',2)[1]
        for target in re.findall(r'\]\(([^)]+)\)',current):
            if '://' in target or target.startswith('#'):continue
            assert (ROOT/name).parent.joinpath(target.split('#')[0]).exists(),(name,target)
            links+=1
    result=dict(status='PASS_PUBLICATION_SCOPE_AND_HISTORY',publication_commit=commit,
        publication_files=len(contract['publication_files']),frozen_files=len(contract['frozen_sha256']),
        historical_files_preserved=1278,links_checked=links,tests=173,source_available_subset_only=True,
        full_pool_capture_complete=False,new_market_replay=False,qualified_win_rate=None,
        whole_history_net_metrics=None,verifier_sha256=sha(Path(__file__)))
    with (PUB/'release_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run(sys.argv[1])
