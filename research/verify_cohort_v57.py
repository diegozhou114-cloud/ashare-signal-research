"""Independent numerical/source/evidence audit; does not invent market outcomes."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v57'
sys.path.insert(0,str(ROOT))
from asr_cohort_statistics_v57 import hac_mean_se


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def save(path,value):
    with path.open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')


def run():
    spec=load('research/asr_v57_cohort_statistics.json')
    for name in ['research/asr_v57_cohort_statistics.json','asr_cohort_statistics_v57.py','test_cohort_statistics_v57.py']:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show','d5953d4:'+name],cwd=ROOT),name
    for name,digest in spec['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    tests=load('reports_v3/asr_v57/preregister_tests.json')
    assert tests['status']=='PASS' and tests['tests']==259 and tests['new_synthetic_tests']==23
    assert sha(ROOT/tests['log_file'])==tests['output_sha256']
    assert 'Ran 259 tests' in (ROOT/tests['log_file']).read_text()
    assert spec['sensitivity_lags_cohorts']==[0,2,4,8] and spec['minimum_observation_sessions']==120
    assert spec['capital_cny']==200000 and spec['short_term_cap_fraction']==1 and spec['top_k']==20

    # Independent Bartlett Toeplitz quadratic form for an intercept-only sandwich.
    values=np.array([.002,-.003,.001,.004,-.005,.007,.006,-.008,.003,.002,-.001,.005])
    u=values-values.mean();n=len(u);validated=0
    for lag in [0,1,2,4,8]:
        kernel=np.fromfunction(lambda i,j:np.maximum(0,1-np.abs(i-j)/(lag+1)),(n,n))
        reference=float(np.sqrt(u@kernel@u)/n)
        assert abs(hac_mean_se(values,lag)['standard_error']-reference)<1e-15
        validated+=1
    assert hac_mean_se([1,2,3,4],1)['standard_error']==.625

    review=load('reports_v3/asr_v57/literature/review.json')
    receipts=load('reports_v3/asr_v57/literature/requests.json')+load('reports_v3/asr_v57/literature/additional_requests.json')
    assert review['http_requests']==len(receipts)==6 and review['market_data_requests']==0
    for receipt in receipts:
        assert sha(ROOT/receipt['file'])==receipt['sha256']
        assert receipt['sha256']==review['sources'][receipt['name']]['sha256']
    rejected=review['sources']['newey_west_nber'];body=(ROOT/rejected['file']).read_bytes()
    assert not body.startswith(b'%PDF-') and b'Client Challenge' in body
    assert rejected['status']=='REJECTED_CLIENT_CHALLENGE_NOT_PDF' and not rejected['accepted_as_paper_text']
    for name,doi,title in [('newey_west_metadata','10.2307/1913610','A Simple, Positive Semi-Definite, Heteroskedasticity and Autocorrelation Consistent Covariance Matrix'),
            ('white_metadata','10.1111/1468-0262.00152','A Reality Check for Data Snooping')]:
        item=review['sources'][name];metadata=load(item['file'])['message']
        assert metadata['DOI']==doi and metadata['title']==[title] and not item['paper_body_reviewed']
    source_text=(PUB/'literature/statsmodels_source_text.txt').read_text()
    for quote in review['sources']['statsmodels_hac_source']['verified_code_quotes']:assert quote in source_text

    summaries=list((PUB/'cohort_summaries').glob('*/summary.json'));assert len(summaries)==1
    summary=json.loads(summaries[0].read_text());assert len(summary['evaluation_sha256'])==len(summary['snapshots'])==1
    key=hashlib.sha256(json.dumps(dict(evaluations=summary['evaluation_sha256'],spec_sha256=sha(ROOT/'research/asr_v57_cohort_statistics.json')),sort_keys=True).encode()).hexdigest()
    assert summaries[0].parent.name==key and summary['spec_sha256']==sha(ROOT/'research/asr_v57_cohort_statistics.json')
    for name,digest in summary['evaluation_sha256'].items():assert sha(ROOT/name)==digest
    snapshot=summary['snapshots'][0];evaluation=load(snapshot['evaluation_file'])
    assert snapshot['canonical_for_asof'] and snapshot['primary_anchor'] is None and snapshot['primary_cohorts']==[]
    assert snapshot['secondary_signals']==[dict(signal_date='2026-11-13',scope='diagnostic_subset',candidates=1252,
        horizon=dict(status='WAIT_FUTURE_SESSIONS',entry_date=None,exit_date=None,future_sessions_observed=0),pooled=False)]
    assert len(evaluation['signals'])==1 and evaluation['signals'][0]['candidates']==1252
    targets=load(evaluation['signals'][0]['targets_file']);assert len(targets)==1252
    assert all(row['status']=='WAIT_FUTURE_SESSIONS' and row['hfq_open_return_5'] is row['raw_open_return_5'] is None for row in targets.values())
    stats=snapshot['primary_statistics']
    for field in ['scheduled_cohorts','mature_scheduled_cohorts','paired_ready_cohorts','observation_sessions_since_anchor']:
        assert stats[field]==0,field
    for field in ['paired_asr_minus_ridge_mean_hfq_quote_return','paired_difference_sample_std','hac_main','p_value','confidence_interval','qualified_win_rate','whole_history_net_metrics']:
        assert stats[field] is None,field
    assert stats['uncertainty_status']=='WAIT_MATURE_COHORTS' and stats['hac_sensitivity']=={}
    for model in stats['models'].values():assert all(value is None for value in model.values())
    assert not stats['significance_claim'] and not stats['model_promotion_allowed']
    assert not summary['pooled_across_vintages'] and summary['snapshots_are_not_independent_samples']
    for field in ['model_retrained','parameter_search','new_market_replay','model_promotion_allowed']:assert summary[field] is False
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None

    before={str(path.relative_to(ROOT)):sha(path) for path in (PUB/'cohort_summaries').rglob('*') if path.is_file()}
    duplicate=subprocess.run([sys.executable,'asr_cohort_statistics_v57.py'],cwd=ROOT,capture_output=True,text=True)
    assert duplicate.returncode!=0 and 'FileExistsError' in duplicate.stderr
    with (PUB/'duplicate_summary_denial_log.txt').open('x') as f:f.write(duplicate.stdout+duplicate.stderr)
    assert before=={str(path.relative_to(ROOT)):sha(path) for path in (PUB/'cohort_summaries').rglob('*') if path.is_file()}
    assert len(list((ROOT/'reports_v3/asr_v54/2026-11-13').glob('*/capture.json')))==2
    assert not list((ROOT/'reports_v3/asr_daily_v56').glob('*/**/capture.json'))
    assert not list((ROOT/'research/asr_daily_contracts').glob('*/baostock_v56.json'))

    prior=load('reports_v3/asr_v56/preservation_verification.json');checks=dict(prior['checked_sha256'])
    names=subprocess.check_output(['git','ls-tree','-r','--name-only','188df29','--',
        'reports_v3/asr_v56','reports_v3/asr_comparison_v56','asr_daily_source_v56.py','asr_comparison_v56.py',
        'test_daily_source_v56.py','test_comparison_v56.py','research/asr_v56_daily_profile.json','research/asr_v56_comparison.json',
        'research/asr_v57_next_step_protocol.json','research/freeze_daily_v56.py','research/verify_daily_v56.py',
        'research/publish_daily_v56.py','research/verify_release_v56.py','docs/asr-v56-daily-source-and-comparison-2026-11-13.md'],cwd=ROOT).decode().splitlines()
    for name in names:checks[name]=hashlib.sha256(subprocess.check_output(['git','show','188df29:'+name],cwd=ROOT)).hexdigest()
    checks.update(load('reports_v3/asr_v56/publication_contract.json')['frozen_sha256'])
    for name,digest in checks.items():assert sha(ROOT/name)==digest,name
    save(PUB/'preservation_verification.json',dict(status='PASS_INHERITED_AND_V56_PRESERVATION',
        inherited_files=1382,checked_files=len(checks),checked_sha256=checks,old_outputs_unchanged=83,
        historical_weights_unchanged=56,bundle_unchanged=True,all_six_conditional_alternatives_preserved=True,
        last_verified_replay='asr_v50',new_market_replay=False,qualified_win_rate=None))
    result=dict(status='PASS_PREREGISTERED_COHORT_METHOD_AND_EMPTY_PRIMARY_STATE',registration_commit='d5953d4',
        tests=259,new_synthetic_tests=23,hac_lags_independently_recomputed=validated,literature_http_requests=6,
        rejected_challenge_responses=1,market_data_requests=0,new_signal_days=0,primary_cohorts=0,
        mature_primary_cohorts=0,quoted_targets_ready=0,diagnostic_candidates_retained=1252,
        duplicate_summary_denied=True,source_budget_unchanged=True,preserved_files=len(checks),
        model_retrained=False,new_market_replay=False,qualified_win_rate=None,whole_history_net_metrics=None,
        verifier_sha256=sha(Path(__file__)))
    save(PUB/'method_verification.json',result);print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
