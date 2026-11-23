"""Freeze daily source/comparison profiles before any new source attempt or outcome."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def sha(name):return hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
def load(name):return json.loads((ROOT/name).read_text())
def save(name,value):
    with (ROOT/name).open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')


def run():
    log='reports_v3/asr_v56/preregister_test_log.txt'
    assert 'Ran 236 tests' in (ROOT/log).read_text() and '\nOK\n' in (ROOT/log).read_text()
    tests=dict(status='PASS',tests=236,v56_tests=40,v56_original_rule_compatibility_tests=14,
        new_synthetic_tests=26,new_market_replay=False,output_sha256=sha(log),
        command='.venv/bin/python -m unittest test_daily_source_v56 test_comparison_v56 test_comparison_v55 test_source_guard_v54 test_forward_baostock_v54 test_forward_tencent_v53 test_forward_v53 test_fractional_settlement_v48 test_transfer_settlement_v45 test_source_adapters_v46 test_physical_replay_v37 test_physical_replay_v36 test_holding_tax_v20 test_execution_v3 test_calendar_v3 test_safety')
    save('reports_v3/asr_v56/preregister_tests.json',tests)
    old=load('research/asr_v54_source_capture.json')
    model_files=[row['file'] for row in old['models'].values()]
    files=['asr_daily_source_v56.py','test_daily_source_v56.py','asr_forward_baostock_v54.py',
        'asr_forward_v53.py','asr_source_guard_v54.py','feature_engine.py',old['universe'],
        'reports_v3/asr_v56/preregister_tests.json',*model_files]
    profile=dict(phase='v56-daily-fixed-cohort-source-profile',registered_at=datetime.now(timezone.utc).isoformat(),
        capital_cny=200000,short_term_cap_fraction=1,models=old['models'],runtime=old['runtime'],
        frozen_sha256={name:sha(name) for name in files},universe=old['universe'],universe_asof='2026-11-13',
        expected_requested=3052,universe_scope='FIXED_2026_11_13_REQUESTED_COHORT',
        top_k=20,history_start=old['history_start'],pilot_symbols=old['pilot_symbols'],
        blocked_http_hosts=old['blocked_http_hosts'],max_runs_per_date=2,minimum_recheck_seconds=1800,
        minimum_query_gap_seconds=.25,consecutive_failure_stop=3,
        budget_roots=['reports_v3/asr_v54','reports_v3/asr_daily_v56'],
        rules=[
            'Prepare and commit a canonical date-bound contract on that Shanghai date after15:10 before capture; never backfill or change the frozen profile in a daily contract.',
            'At most2 source attempts per date across v54/v56, at least1800seconds after prior terminal time. Fail closed on unfinished runs or an existing complete signal; hold one process lock throughout capture.',
            'Exactly one serialized Baostock connection; current provider clocks, benchmark and all4 paired pilots before full collection. Stop after3 consecutive full-collection symbol failures, retain all unattempted identities.',
            'The3052 identities and name exclusions are the frozen November13 cohort, not a refreshed current exchange universe. Current source ST/no-trade flags exclude scoring; complete source coverage means this exact requested cohort only.',
            'Use unchanged raw/hfq normalization, actual CNY amount, shares/100 hands, causal66 float32 and original asr/Ridge weights. No refit, search or feature change.',
            'No signal unless every requested identity is source-complete, and completion/scoring still on the same date. Failed attempts, raw responses, features, rankings and clocks remain independent immutable artifacts.'
        ],status='PAPER_ONLY_BLOCKED',qualified_win_rate=None,whole_history_net_metrics=None)
    save('research/asr_v56_daily_profile.json',profile)
    prior=load('research/asr_v55_comparison.json')
    record='reports_v3/asr_v55/signals/2026-11-13__diagnostic_subset/record.json'
    market='reports_v3/asr_v55/observations/8294a971297904dfab878d5055a05bbf734bb5f8b362b85028fc6b5d10fc36c4.json'
    comparison=dict(prior,phase='v56-daily-source-immutable-prospective-comparison',registered_at=datetime.now(timezone.utc).isoformat(),
        source_profiles={'v56-date-bound-serialized-baostock-fixed-cohort-capture':dict(implementation='asr_daily_source_v56.py',
            sha256=sha('asr_daily_source_v56.py'),scope='primary_source_complete')},
        observation_specs=dict(prior['observation_specs']),legacy_signal_records={record:sha(record)},legacy_markets={market:sha(market)})
    comparison['observation_specs']['v56-date-bound-serialized-baostock-fixed-cohort-capture']=dict(
        daily_profile='research/asr_v56_daily_profile.json',sha256=sha('research/asr_v56_daily_profile.json'))
    comparison['rules']=prior['rules']+[
        'v56 primary source-complete means the frozen November13 requested cohort, never a claim of the refreshed current entire exchange universe.',
        'Keep the pinned v55 diagnostic seal read-only; new signals and observations use v56 directories. Re-evaluating an old seal under a new rule version is not an additional signal day or independent market sample.',
        'A source capture must bind its canonical daily contract, that contract must match the frozen daily profile, and observed benchmark/outcomes/bars must bind to the original capture. Commit market bundles before evaluating.'
    ]
    extra=['asr_comparison_v56.py','test_comparison_v56.py','test_comparison_v55.py','asr_comparison_v55.py',
        'research/asr_v56_daily_profile.json','research/asr_v56_next_step_protocol.json',record,market,
        *[r['file'] for r in prior['observation_specs'].values()]]
    comparison['frozen_sha256']={name:sha(name) for name in dict.fromkeys(files+extra)}
    save('research/asr_v56_comparison.json',comparison)
    print('Frozen source/comparison profiles;236 tests;no new source, ranking or market outcomes')


if __name__=='__main__':run()
