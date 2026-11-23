"""Freeze cohort statistics before examining any primary prospective outcomes."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v57'


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def save(path,value):
    with path.open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')


def run():
    log=PUB/'preregister_final_test_log.txt'
    assert 'Ran 259 tests' in log.read_text() and '\nOK\n' in log.read_text()
    command='.venv/bin/python -m unittest test_cohort_statistics_v57 test_daily_source_v56 test_comparison_v56 test_comparison_v55 test_source_guard_v54 test_forward_baostock_v54 test_forward_tencent_v53 test_forward_v53 test_fractional_settlement_v48 test_transfer_settlement_v45 test_source_adapters_v46 test_physical_replay_v37 test_physical_replay_v36 test_holding_tax_v20 test_execution_v3 test_calendar_v3 test_safety'
    save(PUB/'preregister_tests.json',dict(status='PASS',tests=259,new_synthetic_tests=23,prior_tests=236,
        command=command,log_file=str(log.relative_to(ROOT)),output_sha256=sha(log),new_market_replay=False))
    base=load('research/asr_v56_comparison.json')
    frozen=dict(base['frozen_sha256'])
    names=['asr_cohort_statistics_v57.py','test_cohort_statistics_v57.py','research/asr_v56_comparison.json',
        'research/asr_v57_next_step_protocol.json','reports_v3/asr_v57/preregister_tests.json',
        'reports_v3/asr_v56/summary.json',*[str(p.relative_to(ROOT)) for p in sorted((PUB/'literature').glob('*')) if p.is_file()]]
    frozen.update({name:sha(ROOT/name) for name in names})
    settings=dict(phase='v57-preregistered-paired-cohort-quote-statistics',registered_at=datetime.now(timezone.utc).isoformat(),
        capital_cny=200000,short_term_cap_fraction=1,top_k=20,minimum_observation_sessions=120,
        evaluation_root='reports_v3/asr_comparison_v56/evaluations',
        source_scope='FIXED_2026_11_13_REQUESTED_COHORT',cohort_spacing_benchmark_sessions=5,
        primary_metric='mean of paired asr-minus-Ridge equal-weight top20 hfq-open quote-return differences',
        sensitivity_lags_cohorts=[0,2,4,8],frozen_sha256=frozen,
        methodology=dict(
            unit='One scheduled nonoverlapping five-session signal cohort; stocks, costs, vintages and overlapping signal dates are not independent samples.',
            schedule='Use the v56 observed benchmark calendar and first complete-cohort signal anchor, then every5 sessions. Missing scheduled signals remain missing. Primary overlap/diagnostic signals are retained separately without pooled metrics.',
            target='First subsequent observed-session open to sixth subsequent open. Recompute each saved quote target from its bound source bars before reading saved model summaries.',
            missingness='All matured scheduled cohorts since anchor must have the union of both exact top20 quote targets ready; otherwise both primary pooled model estimates and uncertainty are null. Never drop a missing row or compress time.',
            weighting='Equal weight within each20-stock quote selection, equal weight across cohorts; not score-weighted account exposure or compounded net portfolio return.',
            selection_turnover='1 minus intersection size divided by20 between adjacent scheduled cohort selections; missing immediate predecessor yields null, never jump to a nearest observed selection. No price drift, execution or fee interpretation.',
            dispersion='Sample standard deviation of cohort mean quote returns and of paired differences; within-top20 quote dispersion is separately reported and not used as independent-observation standard error.',
            hac='Center paired cohort differences; Bartlett S=sum(u_t^2)+2*sum_lag[(1-lag/(q+1))*sum_t(u_t*u_(t-lag))]; SE(mean)=sqrt(S)/n; no finite-sample multiplier.',
            main_lag='Documented statsmodels default q=floor(4*(n/100)^(2/9)); software convention, not a claim of optimal bandwidth or theoretical sample sufficiency.',
            sensitivity='Also report all fixed lags0/2/4/8 cohorts (0/10/20/40 benchmark sessions), if lag<n. Do not pick a lag based on estimated performance or uncertainty.',
            gate='HAC standard error withheld below inherited120 observed benchmark sessions since anchor or fewer than2 mature cohorts. Gate is an operational prerequisite, not statistical proof. Descriptive means require complete mature stream.',
            vintage='Produce separate output for every committed v56 evaluation. For each asof session mark the earliest actual observed_at vintage canonical; ties use market hash then evaluation hash. No best-return selection, cross-vintage pooling or independent-sample count.',
            inference='No p-value, confidence interval, sequential significance, equivalence, winner, White Reality Check, SPA or promotion. Repeated looks, finite samples, nonstationarity, sources, execution and settlement remain limits.',
            no_tuning='Do not change models, factors, portfolios, q rules or samples from this future evidence. Any candidate change needs a new chronological protocol and untouched later evidence.'),
        literature_review='reports_v3/asr_v57/literature/review.json',literature_http_requests=6,new_market_requests=0,
        status='PAPER_ONLY_BLOCKED',qualified_win_rate=None,whole_history_net_metrics=None,
        model_retrained=False,parameter_search=False,new_market_replay=False,model_promotion_allowed=False)
    save(ROOT/'research/asr_v57_cohort_statistics.json',settings)
    print('Frozen paired-cohort method;259 tests;23 new synthetic tests;no primary prospective outcomes inspected')


if __name__=='__main__':run()
