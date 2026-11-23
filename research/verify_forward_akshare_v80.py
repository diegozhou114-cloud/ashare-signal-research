"""Independent verification of same-day current-screened forward seal."""
from collections import Counter
from datetime import datetime, time, timezone
import json
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_eastmoney_pairs_v78 import sha, write_json


def read(path):
    return json.loads((ROOT / path).read_text())


def verify(protocol):
    spec = read(protocol)
    public, directory = ROOT / spec['report_directory'], ROOT / spec['data_directory']
    signal = read(public / 'signal.json')
    assert signal['protocol_sha256'] == sha(ROOT / protocol)
    assert subprocess.check_output(['git','show',signal['registration_commit']+':'+protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path,digest in spec['frozen_sha256'].items():
        assert sha(ROOT / path) == digest,path
    local = ZoneInfo('Asia/Shanghai')
    generated = datetime.fromisoformat(signal['generated_at'])
    assert datetime.fromisoformat(spec['registered_at']) <= generated <= datetime.now(timezone.utc)
    assert generated.astimezone(local).date().isoformat() == spec['day']
    assert generated.astimezone(local).time() >= time(15,10)
    context = read(spec['context_protocol'])
    context_public = ROOT / context['report_directory']
    audit = read(context_public / 'context_audit.json')
    assert audit['status'] == 'PASS_CURRENT_CONTEXT_RECEIPTS_AND_SCREENING' and not audit['risk_disagreements']
    assert signal['current_universe_sha256'] == audit['current_universe_sha256'] == sha(ROOT / signal['current_universe'])
    universe = read(signal['current_universe'])
    eligible = [r for r in universe if r['reason'] is None]
    symbols = [r['symbol'] for r in eligible]
    assert all(r['board'] == '主板' and not r['provider_risk_member'] for r in eligible)
    assert len(symbols) == audit['eligible_symbols'] == signal['requested'] == 3052
    sources = read(public / 'sources.json')
    assert [r['symbol'] for r in sources] == symbols
    assert signal['sources_sha256'] == sha(public / 'sources.json')
    assert all(r['ok'] and r['source_mode'] == 'AUDITED_SAME_DATE_CANONICAL_CACHE' for r in sources)
    cache_spec = read(spec['canonical_cache']['protocol'])
    cache = read(ROOT / cache_spec['report_directory'] / 'summary.json')
    assert [r['symbol'] for r in cache['records']] == symbols
    for current,original in zip(sources,cache['records']):
        assert current['bars'] == original['bars'] and current['bars_sha256'] == original['bars_sha256']
        assert sha(ROOT / current['bars']) == current['bars_sha256']
    panel = pd.read_parquet(ROOT / signal['common_input']['file'])
    assert sha(ROOT / signal['common_input']['file']) == signal['common_input']['sha256']
    reference = pd.read_parquet(ROOT / cache_spec['data_directory'] / 'features.parquet')
    assert sha(ROOT / cache_spec['data_directory'] / 'features.parquet') == cache['features_sha256']
    pd.testing.assert_frame_equal(panel,reference,check_exact=True)
    assert len(panel) == signal['candidates'] == cache['current_feature_rows'] == 2845
    exclusions = read(public / 'feature_exclusions.json')
    assert {r['symbol'] for r in exclusions} | set(panel.symbol) == set(symbols)
    assert not ({r['symbol'] for r in exclusions} & set(panel.symbol))
    assert dict(Counter(r['reason'] for r in exclusions)) == signal['feature_exclusion_counts'] == cache['feature_exclusions']
    parity = {}
    assert set(signal['rankings']) == set(spec['models']) == {'asr','ridge','asr_ranker_v58'}
    for name,path in spec['models'].items():
        record = signal['rankings'][name]
        assert sha(ROOT / path) == record['model_sha256']
        model = joblib.load(ROOT / path)
        columns = model['features']
        assert len(columns) == 66 and all(panel[c].dtype == np.dtype('float32') for c in columns)
        prediction = model['model'].predict(panel[columns])
        expected = panel[['date','symbol','turnover20']].assign(score=np.asarray(prediction,dtype=float))
        expected = expected.sort_values(['score','symbol'],ascending=[False,True]).reset_index(drop=True)
        assert sha(ROOT / record['file']) == record['sha256']
        assert record['common_input_sha256'] == signal['common_input']['sha256']
        pd.testing.assert_frame_equal(pd.read_csv(ROOT / record['file']),expected,check_exact=False,rtol=1e-14,atol=1e-14)
        pd.testing.assert_frame_equal(pd.read_csv(public / (name+'_top20.csv')),expected.head(20),check_exact=False,rtol=1e-14,atol=1e-14)
        parity[name] = len(expected)
    context_summary = read(context_public / 'summary.json')
    benchmark_source = next(r for r in context_summary['results'] if r['job'] == 'benchmark_eastmoney')
    assert sha(benchmark_source['benchmark']) == benchmark_source['benchmark_sha256']
    benchmark = pd.read_parquet(benchmark_source['benchmark'])
    assert signal['benchmark_sessions'] == benchmark.date.tolist()
    assert signal['benchmark_asof'] == spec['day'] == benchmark.date.iloc[-1]
    assert signal['quote_clocks'] == audit['clocks']
    assert spec['horizons'] == [1,3,5] and signal['primary_horizon'] == 5
    assert len(signal['target_windows']) == 3
    for window,horizon in zip(signal['target_windows'],[1,3,5]):
        assert window == dict(horizon_sessions=horizon,status='WAIT_FUTURE_SESSIONS',entry_date=None,exit_date=None,future_sessions_observed=0)
    assert signal['source_complete'] and signal['reused_same_date_canonical_snapshot']
    assert signal['new_http_requests'] == len(list(directory.rglob('http/*/request.json'))) == 0
    assert signal['new_training_runs'] == signal['new_account_replays'] == signal['new_legacy_full_pool_signal_days'] == 0
    assert signal['new_current_screened_forward_signal_days'] == 1
    assert not signal['future_returns_tested'] and not signal['model_promoted']
    assert signal['qualified_win_rate'] is signal['whole_history_net_metrics'] is None
    output = dict(status='PASS_CURRENT_SCREENED_FORWARD_SIGNAL_AND_THREE_MODEL_PARITY',
                  verified_at=datetime.now(timezone.utc).isoformat(),verifier_sha256=sha(Path(__file__)),
                  signal_sha256=sha(public / 'signal.json'),requested=len(symbols),feature_rows=len(panel),
                  model_parity_rows=parity,generated_at=signal['generated_at'],new_current_screened_forward_signal_days=1,
                  future_sessions_observed=0,new_http_requests=0,qualified_win_rate=None,
                  ranking_sha256={p.name:sha(p) for p in sorted(public.glob('*ranking.csv'))},
                  top20_sha256={p.name:sha(p) for p in sorted(public.glob('*top20.csv'))})
    write_json(public / 'forward_audit.json',output)
    print(json.dumps(output,ensure_ascii=False))


if __name__ == '__main__':
    verify(sys.argv[1])
