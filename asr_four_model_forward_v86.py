"""Separate prospective four-model cohort; immutable v80/v81 remain independent."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
import subprocess

import joblib
import numpy as np
import pandas as pd

from asr_forward_akshare_v80 import (ROOT, checked, committed, current_context,
    feature_matrix, load_cache, read, sha, target_window, write_json)
from asr_forward_v53 import current_session, main_board
from asr_quote_eval_v81 import collect_originals, stamp

REGISTRY = 'research/asr_v86_four_model.json'
MODELS = ('asr', 'ridge', 'asr_ranker_v58', 'asr_no_upfrac_v85')
PHASE = 'v86-current-screened-four-model-forward-seal'


def paths(day):
    if datetime.fromisoformat(day).date().isoformat() != day:
        raise ValueError('Noncanonical cohort date')
    return (ROOT / 'data_research/asr_v86/cohorts' / day,
            ROOT / 'reports_v3/asr_v86/cohorts' / day,
            ROOT / 'research/asr_daily_contracts' / day / 'four_model_forward_v86.json')


def load_registry():
    committed(ROOT / REGISTRY)
    registry = read(REGISTRY)
    if tuple(registry['models']) != MODELS or registry['horizons'] != [1, 3, 5] or registry['top_k'] != 20:
        raise ValueError('Changed four-model registry')
    for name, digest in registry['frozen_sha256'].items():
        checked(name, digest)
        if not name.startswith(('data_research/', '.venv/')):
            committed(ROOT / name)
    return registry


def score_four(panel, bundles, original_features, candidate_features):
    """Common float32 input; explicit float64 score serialization as in v80."""
    if set(bundles) != set(MODELS) or len(original_features) != 66 or len(candidate_features) != 61:
        raise ValueError('Exactly four registered model schemas required')
    if candidate_features != [c for c in original_features if c not in ['upfrac_' + str(w) for w in (5, 10, 20, 60, 120)]]:
        raise ValueError('Candidate feature ablation changed')
    if (panel.empty or panel.symbol.duplicated().any() or panel.date.nunique() != 1
        or not panel.symbol.map(main_board).all() or panel.symbol.tolist() != sorted(panel.symbol)):
        raise ValueError('Invalid common candidate identities/order/date')
    if any(panel[c].dtype != np.dtype('float32') for c in original_features):
        raise ValueError('Common feature matrix must remain float32')
    rankings = {}
    for name in MODELS:
        columns = candidate_features if name == MODELS[-1] else original_features
        if list(bundles[name]['features']) != columns:
            raise ValueError('Changed model feature order')
        scores = np.asarray(bundles[name]['model'].predict(panel[columns]), dtype=float)
        if scores.shape != (len(panel),) or not np.isfinite(scores).all():
            raise ValueError('Invalid model scores')
        rankings[name] = panel[['date', 'symbol', 'turnover20']].assign(score=scores).sort_values(
            ['score', 'symbol'], ascending=[False, True]).reset_index(drop=True)
    return rankings


def prepare(day, context_protocol, maximum_http_requests=0, cache_protocol=None, factor_profile=None):
    now = datetime.now(timezone.utc)
    current_session(day, now)
    registry = load_registry()
    if day < registry['earliest_signal_date'] or stamp(registry['registered_at']) > now:
        raise ValueError('New candidate cannot enter an earlier signal cohort')
    eligible, _, audit = current_context(dict(day=day, context_protocol=context_protocol))
    if type(maximum_http_requests) is not int or not 0 <= maximum_http_requests <= 7 * len(eligible):
        raise ValueError('Invalid live request budget')
    directory, public, contract = paths(day)
    if directory.exists() or public.exists() or contract.exists():
        raise FileExistsError('Cohort date already reserved')
    context = read(context_protocol)
    files = [REGISTRY, context_protocol, context['report_directory'] + '/summary.json',
             context['report_directory'] + '/context_audit.json', audit['current_universe']]
    spec = dict(phase='v86-dated-four-model-forward-protocol', day=day, registered_at=now.isoformat(),
                registry=REGISTRY, registry_sha256=sha(ROOT / REGISTRY), context_protocol=context_protocol,
                data_directory=str(directory.relative_to(ROOT)), report_directory=str(public.relative_to(ROOT)),
                signal=str((public / 'signal.json').relative_to(ROOT)), maximum_http_requests=maximum_http_requests,
                factor_profile=factor_profile, history_start='2025-01-01', models=registry['models'])
    if factor_profile:
        files.append(factor_profile)
    if cache_protocol:
        files.append(cache_protocol)
        spec['canonical_cache'] = dict(protocol=cache_protocol)
        load_cache(dict(spec, day=day), [r['symbol'] for r in eligible])
    spec['frozen_sha256'] = {p:sha(ROOT / p) for p in files}
    contract.parent.mkdir(parents=True, exist_ok=True)
    write_json(contract, spec)
    return contract


def load_profile(protocol):
    committed(ROOT / protocol)
    spec, registry = read(protocol), load_registry()
    directory, public, canonical = paths(spec['day'])
    if ((ROOT / protocol).resolve() != canonical or spec['phase'] != 'v86-dated-four-model-forward-protocol'
        or spec['day'] < registry['earliest_signal_date'] or spec['models'] != registry['models']
        or spec['registry'] != REGISTRY or spec['registry_sha256'] != sha(ROOT / REGISTRY)
        or ROOT / spec['data_directory'] != directory or ROOT / spec['report_directory'] != public
        or ROOT / spec['signal'] != public / 'signal.json'):
        raise ValueError('Changed dated cohort identity or namespace')
    current_session(spec['day'], stamp(spec['registered_at']))
    if stamp(spec['registered_at']) < stamp(registry['registered_at']):
        raise ValueError('Dated registration predates model registry')
    for path, digest in spec['frozen_sha256'].items():
        checked(path, digest); committed(ROOT / path)
    required = {REGISTRY, spec['context_protocol']}
    context = read(spec['context_protocol'])
    required.update(context['report_directory'] + '/' + n for n in ('summary.json', 'context_audit.json'))
    audit = read(context['report_directory'] + '/context_audit.json')
    required.add(audit['current_universe'])
    if spec.get('canonical_cache'):
        required.add(spec['canonical_cache']['protocol'])
    if spec.get('factor_profile'):
        required.add(spec['factor_profile'])
    if not required.issubset(spec['frozen_sha256']) or spec['history_start'] != '2025-01-01':
        raise ValueError('Missing registered dated inputs')
    if type(spec['maximum_http_requests']) is not int or not 0 <= spec['maximum_http_requests'] <= 7 * audit['eligible_symbols']:
        raise ValueError('Invalid registered request budget')
    return spec, registry


def run(protocol):
    spec, registry = load_profile(protocol)
    now = datetime.now(timezone.utc)
    current_session(spec['day'], now)
    if stamp(spec['registered_at']) > now:
        raise ValueError('Future registration')
    eligible, benchmark, audit = current_context(spec)
    symbols = [r['symbol'] for r in eligible]
    cache = load_cache(spec, symbols) or {}
    directory, public, _ = paths(spec['day'])
    directory.mkdir(parents=True, exist_ok=False); public.mkdir(parents=True, exist_ok=False)
    records, requests = collect_originals(symbols, cache, directory, spec['day'],
                                         spec['maximum_http_requests'], spec['factor_profile'])
    write_json(public / 'sources.json', records)
    if not all(r['ok'] for r in records):
        write_json(public / 'failed_capture.json', dict(status='INCOMPLETE_CURRENT_SOURCE_NO_SIGNAL',
                   requested=len(symbols), known_sources=sum(r['ok'] for r in records), new_http_requests=requests))
        raise ValueError('Incomplete source capture; no partial-pool signal')
    panel, exclusions = feature_matrix(records, eligible, spec['day'])
    bundles = {name:joblib.load(checked(path, registry['frozen_sha256'][path])) for name,path in spec['models'].items()}
    rankings = score_four(panel, bundles, registry['original_features'], registry['candidate_features'])
    panel_path = directory / 'features.parquet'; panel.to_parquet(panel_path, index=False)
    output = dict(phase=PHASE, signal_date=spec['day'], protocol=protocol, protocol_sha256=sha(ROOT / protocol),
        registry_sha256=sha(ROOT / REGISTRY), registration_commit=subprocess.check_output(
            ['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        requested=len(symbols), source_complete=True, candidates=len(panel),
        current_universe=audit['current_universe'], current_universe_sha256=audit['current_universe_sha256'],
        sources_file=str((public / 'sources.json').relative_to(ROOT)), sources_sha256=sha(public / 'sources.json'),
        common_input=dict(file=str(panel_path.relative_to(ROOT)), sha256=sha(panel_path)),
        benchmark_sessions=benchmark.date.tolist(), quote_clocks=audit['clocks'], rankings={},
        feature_exclusion_counts=dict(Counter(r['reason'] for r in exclusions)), top_k=20,
        target_windows=[target_window(spec['day'], benchmark.date.tolist(), h) for h in (1, 3, 5)],
        new_http_requests=requests, new_training_runs=0, new_account_replays=0, model_promoted=False,
        historical_st_complete=False, historical_pit_complete=False,
        qualified_win_rate=None, whole_history_net_metrics=None)
    for name, ranking in rankings.items():
        path = public / (name + '_ranking.csv'); ranking.to_csv(path, index=False)
        ranking.head(20).to_csv(public / (name + '_top20.csv'), index=False)
        output['rankings'][name] = dict(file=str(path.relative_to(ROOT)), sha256=sha(path),
            common_input_sha256=sha(panel_path), model_sha256=registry['frozen_sha256'][spec['models'][name]])
    write_json(public / 'feature_exclusions.json', exclusions)
    output['generated_at'] = datetime.now(timezone.utc).isoformat()
    current_session(spec['day'], stamp(output['generated_at']))
    write_json(public / 'signal.json', output)
    return public / 'signal.json'


def signal_inputs(protocol):
    spec, registry = load_profile(protocol)
    signal = read(spec['signal']); committed(ROOT / spec['signal'])
    if (signal['phase'] != PHASE or signal['protocol'] != protocol or signal['protocol_sha256'] != sha(ROOT / protocol)
        or signal['registry_sha256'] != sha(ROOT / REGISTRY) or signal['signal_date'] != spec['day']
        or not signal['source_complete'] or set(signal['rankings']) != set(MODELS)):
        raise ValueError('Changed four-model signal identity')
    current_session(spec['day'], stamp(signal['generated_at']))
    if not stamp(spec['registered_at']) <= stamp(signal['generated_at']) <= datetime.now(timezone.utc):
        raise ValueError('Signal availability clock invalid')
    panel = pd.read_parquet(checked(signal['common_input']['file'], signal['common_input']['sha256']))
    eligible, benchmark, audit = current_context(spec)
    if (signal['requested'] != len(eligible) or signal['benchmark_sessions'] != benchmark.date.tolist()
        or signal['quote_clocks'] != audit['clocks'] or signal['current_universe'] != audit['current_universe']
        or signal['current_universe_sha256'] != audit['current_universe_sha256']):
        raise ValueError('Signal context identity changed')
    sources = read(checked(signal['sources_file'], signal['sources_sha256'])); committed(ROOT / signal['sources_file'])
    if [r['symbol'] for r in sources] != [r['symbol'] for r in eligible] or not all(r['ok'] for r in sources):
        raise ValueError('Incomplete original source denominator')
    for row in sources:
        checked(row['bars'], row['bars_sha256'])
    if len(panel) != signal['candidates'] or not panel.date.eq(spec['day']).all():
        raise ValueError('Changed common candidate matrix')
    bundles = {n:joblib.load(checked(p, registry['frozen_sha256'][p])) for n,p in spec['models'].items()}
    expected = score_four(panel, bundles, registry['original_features'], registry['candidate_features'])
    rankings = {}
    for name in MODELS:
        row = signal['rankings'][name]
        if (row['common_input_sha256'] != signal['common_input']['sha256']
            or row['model_sha256'] != registry['frozen_sha256'][spec['models'][name]]):
            raise ValueError('Changed ranking input/weight identity')
        rankings[name] = pd.read_csv(checked(row['file'], row['sha256'])); committed(ROOT / row['file'])
        pd.testing.assert_frame_equal(rankings[name], expected[name], check_exact=False, rtol=1e-14, atol=1e-14)
    return signal, rankings, panel.symbol.tolist()


def quote_metrics(rankings, targets, top_k=20):
    if set(rankings) != set(MODELS) or type(top_k) is not int or top_k < 1:
        raise ValueError('All four models and positive integer top count required')
    dates = set()
    for frame in rankings.values():
        if (frame.empty or frame.symbol.duplicated().any() or set(frame.symbol) != set(targets)
            or not frame.symbol.map(main_board).all() or not np.isfinite(frame.score).all()
            or frame.symbol.tolist() != frame.sort_values(['score', 'symbol'], ascending=[False, True]).symbol.tolist()):
            raise ValueError('Changed full candidate ranking/order')
        dates.update(frame.date)
    if len(dates) != 1:
        raise ValueError('Different signal dates')
    for row in targets.values():
        values = [row['canonical_open_return'], row['raw_open_return']]
        if (values[0] is None) != (values[1] is None) or any(v is not None and not np.isfinite(v) for v in values):
            raise ValueError('Invalid or unpaired quote targets')
    selected = {n:rankings[n].symbol.head(top_k).tolist() for n in MODELS}
    union = set().union(*(set(v) for v in selected.values()))
    ready = all(targets[s]['canonical_open_return'] is not None for s in union)
    result = dict(top_k=top_k, required_union_count=len(union), paired_top_k_quotes_ready=ready,
                  models={}, paired_differences={}, qualified_win_rate=None)
    for name in MODELS:
        frame = rankings[name]
        values = dict(selected_count=len(selected[name]), known_selected_targets=sum(
            targets[s]['canonical_open_return'] is not None for s in selected[name]),
            mean_canonical_quote_return=None, positive_canonical_quote_fraction=None,
            mean_raw_quote_return=None, all_candidate_rank_ic=None)
        if ready:
            returns = np.asarray([targets[s]['canonical_open_return'] for s in selected[name]], dtype=float)
            values.update(mean_canonical_quote_return=float(returns.mean()),
                positive_canonical_quote_fraction=float((returns > 0).mean()),
                mean_raw_quote_return=float(np.mean([targets[s]['raw_open_return'] for s in selected[name]])))
        returns = pd.Series([targets[s]['canonical_open_return'] for s in frame.symbol], dtype=float)
        if returns.notna().all() and returns.nunique() > 1 and frame.score.nunique() > 1:
            value = pd.Series(frame.score.to_numpy()).corr(returns, method='spearman')
            values['all_candidate_rank_ic'] = float(value) if np.isfinite(value) else None
        result['models'][name] = values
    for left, right in combinations(MODELS, 2):
        result['paired_differences'][left + '_minus_' + right] = (result['models'][left]['mean_canonical_quote_return'] -
            result['models'][right]['mean_canonical_quote_return']) if ready else None
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    p = commands.add_parser('prepare'); p.add_argument('--day', required=True); p.add_argument('--context-protocol', required=True)
    p.add_argument('--maximum-http-requests', type=int, default=0); p.add_argument('--cache-protocol'); p.add_argument('--factor-profile')
    commands.add_parser('run').add_argument('protocol')
    args = parser.parse_args()
    result = (prepare(args.day, args.context_protocol, args.maximum_http_requests, args.cache_protocol, args.factor_profile)
              if args.action == 'prepare' else run(args.protocol))
    print(result.relative_to(ROOT))
