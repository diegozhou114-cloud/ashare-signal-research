"""Seal three-model forward signals using current context and ASRDataClient.

An audited same-day canonical snapshot can be reused without another download.
New dates use the same ASRDataClient instance throughout the batch for failover.
"""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import joblib
import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_forward_v53 import LOCAL, current_session, feature_row, name_reason, score_same_input
from asr_market_data import ASRDataClient


def read(path):
    return json.loads((ROOT / path).read_text())


def committed(path):
    name = str(Path(path).resolve().relative_to(ROOT))
    if (ROOT / name).read_bytes() != subprocess.check_output(['git', 'show', 'HEAD:'+name], cwd=ROOT):
        raise ValueError('Uncommitted forward input: '+name)


def checked(path, digest):
    path = ROOT / path
    if sha(path) != digest:
        raise ValueError('Changed forward evidence: '+str(path))
    return path


def target_window(day, sessions, horizon):
    if horizon not in (1, 3, 5):
        raise ValueError('Unregistered holding horizon')
    if sessions != sorted(set(sessions)) or day not in sessions:
        raise ValueError('Signal absent from ordered unique observed calendar')
    future = sessions[sessions.index(day)+1:]
    return dict(horizon_sessions=horizon, status='QUOTE_WINDOW_OBSERVED' if len(future) >= horizon+1 else 'WAIT_FUTURE_SESSIONS',
                entry_date=future[0] if future else None,
                exit_date=future[horizon] if len(future) >= horizon+1 else None,
                future_sessions_observed=len(future))


def current_context(spec):
    context = read(spec['context_protocol'])
    public = ROOT / context['report_directory']
    summary, audit = read(public / 'summary.json'), read(public / 'context_audit.json')
    if context['day'] != spec['day'] or audit['day'] != spec['day']:
        raise ValueError('Wrong current-context date')
    if audit['status'] != 'PASS_CURRENT_CONTEXT_RECEIPTS_AND_SCREENING' or audit['risk_disagreements']:
        raise ValueError('Missing current source/risk agreement')
    checked(public / 'summary.json', audit['summary_sha256'])
    checked(ROOT / spec['context_protocol'], summary['spec_sha256'])
    universe = read(checked(audit['current_universe'], audit['current_universe_sha256']))
    eligible = [r for r in universe if r['reason'] is None]
    if len(eligible) != audit['eligible_symbols'] or len({r['symbol'] for r in eligible}) != len(eligible):
        raise ValueError('Current-pool identity mismatch')
    if any(r['board'] != '主板' or r['provider_risk_member'] or name_reason(r['name']) for r in eligible):
        raise ValueError('Non-main/risk identity in requested current pool')
    jobs = {r['job']:r for r in summary['results']}
    benchmark_source = jobs.get('benchmark_eastmoney')
    if not benchmark_source or not benchmark_source['ok']:
        benchmark_source = jobs.get('benchmark_sina')
    if not benchmark_source or not benchmark_source['ok']:
        raise ValueError('No current benchmark')
    benchmark_path = checked(benchmark_source['benchmark'], benchmark_source['benchmark_sha256'])
    benchmark = pd.read_parquet(benchmark_path)
    if benchmark.date.iloc[-1] != spec['day'] or benchmark.date.duplicated().any():
        raise ValueError('Stale or duplicate benchmark')
    for file in [public / 'summary.json', public / 'context_audit.json', ROOT / audit['current_universe']]:
        committed(file)
    return eligible, benchmark, audit


def load_cache(spec, symbols):
    cache = spec.get('canonical_cache')
    if not cache:
        return None
    source_spec = read(cache['protocol'])
    public = ROOT / source_spec['report_directory']
    summary, audit = read(public / 'summary.json'), read(public / 'source_and_model_audit.json')
    if source_spec['end'] != spec['day']:
        raise ValueError('A prior-date cache cannot replace current collection')
    if audit['status'] != 'PASS_TRAINING_CONVENTION_SOURCE_AND_THREE_MODEL_PARITY':
        raise ValueError('Unaudited canonical cache')
    checked(public / 'summary.json', audit['summary_sha256'])
    if summary['spec_sha256'] != sha(ROOT / cache['protocol']):
        raise ValueError('Changed cache protocol')
    records = {r['symbol']:r for r in summary['records']}
    if set(records) != set(symbols) or len(records) != len(summary['records']):
        raise ValueError('Cache must cover exactly the current requested pool')
    for path in [public / 'summary.json', public / 'source_and_model_audit.json', ROOT / cache['protocol']]:
        committed(path)
    for row in records.values():
        checked(row['bars'], row['bars_sha256'])
    return records


def source_rows(spec, eligible, directory, cache, client_factory=ASRDataClient):
    client = client_factory(directory / 'live_sources', spec.get('factor_profile')) if cache is None else None
    records, failures = [], 0
    for identity in eligible:
        symbol = identity['symbol']
        if cache is not None:
            source = cache[symbol]
            record = dict(symbol=symbol, ok=True, bars=source['bars'], bars_sha256=source['bars_sha256'],
                          provider_name=source['provider_name'], source_mode='AUDITED_SAME_DATE_CANONICAL_CACHE')
        else:
            record = client.fetch(symbol, spec['history_start'], spec['day'])
            record['source_mode'] = 'ASRDataClient'
        records.append(record)
        failures = 0 if record['ok'] else failures+1
        if failures >= 3:
            break
    complete = len(records) == len(eligible) and all(r['ok'] for r in records)
    return records, complete


def feature_matrix(records, identities, day):
    names = {r['symbol']:r['name'] for r in identities}
    parts, exclusions = [], []
    for row in records:
        path = checked(row['bars'], row['bars_sha256'])
        bars = pd.read_parquet(path)
        values, reason = feature_row(bars, day)
        provider_reason = name_reason(row['provider_name']) if row.get('provider_name') is not None else None
        reason = name_reason(names[row['symbol']]) or provider_reason or reason
        if reason:
            exclusions.append(dict(symbol=row['symbol'], reason=reason))
        else:
            values['date'], values['symbol'] = day, row['symbol']
            values['turnover20'] = float(bars.amount.tail(20).mean())
            parts.append(values)
    if not parts:
        raise ValueError('No eligible current feature rows')
    return pd.concat(parts, ignore_index=True).sort_values('symbol').reset_index(drop=True), exclusions


def run(protocol):
    spec = read(protocol)
    committed(ROOT / protocol)
    for path, digest in spec['frozen_sha256'].items():
        checked(path, digest)
    now = datetime.now(timezone.utc)
    current_session(spec['day'], now)
    current_session(spec['day'], datetime.fromisoformat(spec['registered_at']))
    if datetime.fromisoformat(spec['registered_at']) > now:
        raise ValueError('Forward protocol registration is in future')
    eligible, benchmark, context_audit = current_context(spec)
    cache = load_cache(spec, [r['symbol'] for r in eligible])
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    records, complete = source_rows(spec, eligible, directory, cache)
    if len(list(directory.rglob('http/*/request.json'))) > spec['maximum_http_requests']:
        raise ValueError('Registered acquisition budget exceeded')
    write_json(public / 'sources.json', records)
    if not complete:
        write_json(public / 'failed_capture.json', dict(status='INCOMPLETE_CURRENT_SOURCE_NO_SIGNAL',
                   requested=len(eligible), attempted=len(records), source_failed=sum(not r['ok'] for r in records),
                   unattempted=[r['symbol'] for r in eligible[len(records):]], qualified_win_rate=None))
        raise ValueError('Incomplete source capture; no partial-pool signal')
    panel, exclusions = feature_matrix(records, eligible, spec['day'])
    bundles = {name:joblib.load(ROOT / path) for name,path in spec['models'].items()}
    features = bundles['asr']['features']
    if any(b['features'] != features for b in bundles.values()) or len(features) != 66:
        raise ValueError('Different model feature schemas')
    if any(panel[c].dtype != np.dtype('float32') for c in features):
        raise ValueError('Changed model feature precision')
    panel_path = directory / 'features.parquet'
    panel.to_parquet(panel_path, index=False)
    rankings = score_same_input(panel, bundles)
    current_session(spec['day'], datetime.now(timezone.utc))
    output = dict(phase='v80-current-screened-three-model-forward-seal',signal_date=spec['day'],
                  generated_at=datetime.now(timezone.utc).isoformat(), protocol=protocol,protocol_sha256=sha(ROOT / protocol),
                  registration_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                  scope='CURRENT_OFFICIAL_RETURNED_POOL_WITH_CROSSCHECKED_RISK_SCREEN',
                  requested=len(eligible),source_complete=True,candidates=len(panel),
                  feature_exclusion_counts=dict(Counter(r['reason'] for r in exclusions)),
                  current_universe=context_audit['current_universe'],current_universe_sha256=context_audit['current_universe_sha256'],
                  sources_file=str((public / 'sources.json').relative_to(ROOT)),sources_sha256=sha(public / 'sources.json'),
                  common_input=dict(file=str(panel_path.relative_to(ROOT)),sha256=sha(panel_path)),
                  benchmark_sessions=benchmark.date.tolist(),benchmark_asof=benchmark.date.iloc[-1],
                  quote_clocks=context_audit['clocks'],rankings={},
                  target_windows=[target_window(spec['day'],benchmark.date.tolist(),h) for h in spec['horizons']],
                  primary_horizon=5,secondary_horizons=[1,3],top_k=20,
                  new_http_requests=len(list(directory.rglob('http/*/request.json'))),
                  reused_same_date_canonical_snapshot=cache is not None,new_current_screened_forward_signal_days=1,
                  new_legacy_full_pool_signal_days=0,current_snapshot_crosschecked=True,
                  szse_file_completeness_independently_certified=False,historical_st_complete=False,historical_pit_complete=False,
                  new_training_runs=0,new_account_replays=0,future_returns_tested=False,
                  qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False)
    for name,ranking in rankings.items():
        path = public / (name+'_ranking.csv'); ranking.to_csv(path,index=False)
        ranking.head(spec['top_k']).to_csv(public / (name+'_top20.csv'),index=False)
        output['rankings'][name] = dict(file=str(path.relative_to(ROOT)),sha256=sha(path),
                                       common_input_sha256=sha(panel_path),model_sha256=sha(ROOT / spec['models'][name]))
    write_json(public / 'feature_exclusions.json',exclusions)
    output['generated_at'] = datetime.now(timezone.utc).isoformat()
    current_session(spec['day'], datetime.fromisoformat(output['generated_at']))
    write_json(public / 'signal.json',output)
    print(json.dumps({k:v for k,v in output.items() if k != 'benchmark_sessions'},ensure_ascii=False))
    return output


if __name__ == '__main__':
    run(sys.argv[1])
