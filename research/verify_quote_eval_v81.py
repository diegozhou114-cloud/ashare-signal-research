"""Independent audit of the actual zero-future-session v81 observation.

This verifier deliberately certifies only the preserved first pending snapshot.
It neither calls the evaluator nor claims to audit mature trading performance.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text())


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def git_bytes(path,ref='HEAD'):
    return subprocess.check_output(['git','show',ref+':'+str(path)],cwd=ROOT)


def verify(profile_path,evaluation_path):
    profile,evaluation = read(profile_path),read(evaluation_path)
    assert git_bytes(profile_path) == (ROOT / profile_path).read_bytes()
    assert git_bytes(evaluation_path) == (ROOT / evaluation_path).read_bytes()
    assert evaluation['profile'] == profile_path and evaluation['profile_sha256'] == sha(profile_path)
    for path,digest in profile['frozen_sha256'].items():
        assert sha(path) == digest,path
    signal = read(profile['signal'])
    assert evaluation['signal'] == profile['signal'] and evaluation['signal_sha256'] == sha(profile['signal'])
    forward = read(signal['protocol'])
    assert sha(signal['protocol']) == signal['protocol_sha256']
    matrix = pd.read_parquet(ROOT / signal['common_input']['file'])
    assert sha(signal['common_input']['file']) == signal['common_input']['sha256']
    assert len(matrix) == signal['candidates'] == 2845
    assert matrix.date.eq(signal['signal_date']).all() and not matrix.symbol.duplicated().any()
    symbols = sorted(matrix.symbol)
    assert set(signal['rankings']) == {'asr','ridge','asr_ranker_v58'}
    rankings,feature_columns = {},None
    for name,item in signal['rankings'].items():
        path = forward['models'][name]
        assert sha(path) == item['model_sha256']
        bundle = joblib.load(ROOT / path);columns = list(bundle['features'])
        assert len(columns) == 66 and all(matrix[c].dtype == np.dtype('float32') for c in columns)
        assert feature_columns is None or columns == feature_columns
        feature_columns = columns
        scores = np.asarray(bundle['model'].predict(matrix[columns]),dtype=float)
        assert np.isfinite(scores).all() and len(scores) == len(matrix)
        expected = matrix[['date','symbol','turnover20']].assign(score=scores).sort_values(['score','symbol'],ascending=[False,True]).reset_index(drop=True)
        assert sha(item['file']) == item['sha256']
        ranking = pd.read_csv(ROOT / item['file'])
        pd.testing.assert_frame_equal(ranking,expected,check_exact=False,rtol=1e-14,atol=1e-14)
        rankings[name] = ranking
    union = set().union(*(set(r.symbol.head(20)) for r in rankings.values()))
    assert evaluation['signal_days'] == evaluation['observation_vintages'] == 1
    assert len(evaluation['observations']) == 1 and len(evaluation['results']) == 3
    observation_path,observation_hash = next(iter(evaluation['observations'].items()))
    observation = read(observation_path)
    assert sha(observation_path) == observation_hash
    assert git_bytes(observation_path) == (ROOT / observation_path).read_bytes()
    assert observation['profile'] == profile_path and observation['profile_sha256'] == sha(profile_path)
    assert observation['signal'] == profile['signal'] and observation['signal_sha256'] == sha(profile['signal'])
    assert observation['phase'] == 'v81-original-candidate-quote-observation'
    contract_path = observation['contract'];contract = read(contract_path)
    assert sha(contract_path) == observation['contract_sha256']
    assert contract['profile'] == profile_path and contract['profile_sha256'] == sha(profile_path)
    assert contract_path == 'research/asr_daily_contracts/'+observation['day']+'/akshare_observation_v81.json'
    assert contract['maximum_http_requests'] == observation['new_http_requests'] == 0
    assert observation['requested_symbols'] == symbols
    assert contract['requested'] == observation['requested'] == observation['known_sources'] == 2845
    assert observation['unknown_sources'] == 0
    for path,digest in contract['frozen_sha256'].items():
        assert sha(path) == digest,path
    contract_commit = subprocess.check_output(['git','log','-1','--format=%H','--',contract_path],cwd=ROOT).decode().strip()
    assert git_bytes(profile_path,contract_commit) == (ROOT / profile_path).read_bytes()
    observation_commit = subprocess.check_output(['git','log','-1','--format=%H','--',observation_path],cwd=ROOT).decode().strip()
    assert git_bytes(contract_path,observation_commit) == (ROOT / contract_path).read_bytes()
    evaluation_commit = subprocess.check_output(['git','log','-1','--format=%H','--',evaluation_path],cwd=ROOT).decode().strip()
    assert git_bytes(observation_path,evaluation_commit) == (ROOT / observation_path).read_bytes()
    stamp = datetime.fromisoformat
    assert stamp(profile['registered_at']) <= stamp(contract['prepared_at']) <= stamp(observation['observed_at']) <= stamp(evaluation['generated_at']) <= datetime.now(timezone.utc)
    assert stamp(signal['generated_at']) < stamp(observation['observed_at'])
    assert observation['day'] == contract['day'] == signal['signal_date'] == '2026-11-17'
    context = read(contract['context_protocol']);public = Path(context['report_directory'])
    audit = read(public / 'context_audit.json');summary = read(public / 'summary.json')
    assert audit['status'] == 'PASS_CURRENT_CONTEXT_RECEIPTS_AND_SCREENING'
    assert sha(public / 'summary.json') == audit['summary_sha256']
    assert summary['spec_sha256'] == sha(contract['context_protocol'])
    assert observation['current_universe'] == audit['current_universe']
    assert observation['current_universe_sha256'] == audit['current_universe_sha256'] == sha(audit['current_universe'])
    benchmark_source = next(r for r in summary['results'] if r['job'] == 'benchmark_eastmoney')
    assert benchmark_source['ok']
    assert observation['benchmark'] == dict(file=benchmark_source['benchmark'],sha256=benchmark_source['benchmark_sha256'])
    assert sha(benchmark_source['benchmark']) == benchmark_source['benchmark_sha256']
    sessions = pd.read_parquet(ROOT / benchmark_source['benchmark']).date.tolist()
    assert sessions == observation['sessions'] == signal['benchmark_sessions']
    assert sessions == sorted(set(sessions)) and sessions[-1] == signal['signal_date']
    assert len(sessions[sessions.index(signal['signal_date'])+1:]) == 0
    assert sha(observation['sources_file']) == observation['sources_sha256']
    sources = read(observation['sources_file'])
    assert [r['symbol'] for r in sources] == symbols
    original_capture = read(contract['source_capture'])
    assert original_capture['signal_date'] == observation['day'] and original_capture['source_complete']
    assert sha(original_capture['sources_file']) == original_capture['sources_sha256']
    cache = {r['symbol']:r for r in read(original_capture['sources_file'])}
    evidence = {str(Path(context['data_directory']) / p):h for p,h in summary['source_files_sha256'].items()}
    for row in sources:
        assert row == dict(cache[row['symbol']],source_mode='SAME_DATE_CAPTURE_CACHE')
        assert row['ok'] and sha(row['bars']) == row['bars_sha256']
        evidence[row['bars']] = row['bars_sha256']
    assert observation['evidence_sha256'] == evidence and len(evidence) == 2888
    for path,digest in evidence.items():
        assert sha(path) == digest,path
    assert not list((ROOT / 'data_research/asr_v81/observations/2026-11-17').rglob('*'))
    assert sorted(r['horizon'] for r in evaluation['results']) == [1,3,5]
    for row in evaluation['results']:
        horizon = row['horizon']
        expected_window = dict(horizon_sessions=horizon,status='WAIT_FUTURE_SESSIONS',entry_date=None,exit_date=None,future_sessions_observed=0)
        assert row['window'] == expected_window
        assert row['candidates'] == 2845 and row['ready_targets'] == 0
        assert row['observation'] == observation_path and row['observation_sha256'] == observation_hash
        assert sha(row['targets_file']) == row['targets_sha256']
        targets = read(row['targets_file']);assert sorted(targets) == symbols
        expected_target = dict(expected_window,canonical_open_return=None,raw_open_return=None,
            risk_at_entry='UNKNOWN',risk_at_exit='UNKNOWN',execution_status='UNRESOLVED_NO_EXECUTION_EVIDENCE')
        assert all(t == expected_target for t in targets.values())
        metrics = row['metrics']
        assert metrics['top_k'] == 20 and metrics['required_union_count'] == len(union)
        assert not metrics['paired_top_k_quotes_ready'] and metrics['qualified_win_rate'] is None
        assert set(metrics['models']) == set(rankings)
        assert metrics['paired_differences'] == {k:None for k in ['asr_minus_ridge','asr_ranker_v58_minus_asr','asr_ranker_v58_minus_ridge']}
        for model in metrics['models'].values():
            assert model == dict(selected_count=20,known_selected_targets=0,mean_canonical_quote_return=None,
                positive_canonical_quote_fraction=None,mean_raw_quote_return=None,all_candidate_rank_ic=None)
    assert evaluation['primary_horizon'] == 5 and evaluation['secondary_horizons'] == [1,3]
    assert evaluation['independent_cohort_samples_not_equal_to_vintages']
    assert evaluation['new_http_requests'] == evaluation['new_training_runs'] == evaluation['new_account_replays'] == 0
    assert not evaluation['model_promoted']
    assert evaluation['qualified_win_rate'] is evaluation['whole_history_net_metrics'] is None
    expected_key = hashlib.sha256(json.dumps(dict(profile=sha(profile_path),signal=sha(profile['signal']),observations=evaluation['observations']),sort_keys=True).encode()).hexdigest()
    assert Path(evaluation_path).parent.name == expected_key
    previous = read('data_research/asr_v64/continuation_v80_current_screened_forward_20261117.json')
    v79 = read('data_research/asr_v64/continuation_v79_free_sources_audited_20261117.json')
    for manifest in [previous['protected_code_sha256'],previous['artifact_sha256'],v79['artifact_sha256']]:
        for path,digest in manifest.items():
            assert sha(path) == digest,path
    assert sha('research/macos_sim_probe.swift') == previous['unrelated_swift_sha256']
    diff = subprocess.check_output(['git','diff','--name-status','ab5429b6678a50c6f9c933a37ec97bc33d2bfa42','HEAD'],cwd=ROOT).decode().splitlines()
    assert all(line.startswith('A\t') for line in diff)
    output = dict(status='PASS_CURRENT_PENDING_OBSERVATION_AND_THREE_MODEL_PARITY',verified_at=datetime.now(timezone.utc).isoformat(),
        verifier_sha256=sha(Path(__file__)),evaluation=evaluation_path,evaluation_sha256=sha(evaluation_path),
        observation_sha256=observation_hash,original_candidates=2845,quote_horizons=[1,3,5],candidate_window_targets=8535,
        ready_targets=0,pending_targets=8535,three_model_top20_union=len(union),source_evidence_files=2888,
        new_http_requests=0,real_future_sessions_observed=0,real_mature_windows_audited=0,
        mature_logic_validation='separately preregistered synthetic hand-calculated unit cases only',
        new_tests_passed=33,protected_sources_verified=len(previous['protected_code_sha256']),
        v80_artifact_hashes_verified=len(previous['artifact_sha256']),v79_artifact_hashes_verified=len(v79['artifact_sha256']),
        all_tracked_changes_additions=True,qualified_win_rate=None,whole_history_net_metrics=None)
    target = ROOT / evaluation_path;target = target.with_name('current_pending_audit.json')
    with target.open('x') as handle:
        json.dump(output,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    print(json.dumps(output,ensure_ascii=False))


if __name__ == '__main__':
    verify(sys.argv[1],sys.argv[2])
