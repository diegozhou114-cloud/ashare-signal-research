"""One frozen LambdaMART candidate; training and same-day diagnostics only."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time

import joblib
import lightgbm
from lightgbm import LGBMRanker
import numpy as np
import pandas as pd

from model_pipeline_v3 import prepare
from asr_forward_v53 import current_session, main_board, score_same_input

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v58_ranker_candidate.json'
PUB = 'reports_v3/asr_v58'
DATA = 'data_research/asr_v58'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_new(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def committed(name, commit='HEAD'):
    if (ROOT/name).read_bytes() != subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT):
        raise ValueError('Uncommitted input: '+name)


def load_spec():
    committed(SPEC)
    spec = json.loads((ROOT/SPEC).read_text())
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT).decode().strip()
    committed(SPEC, commit)
    for name, digest in spec['frozen_sha256'].items():
        if sha(ROOT/name) != digest:
            raise ValueError('Changed frozen input: '+name)
        if not name.startswith('data_research/'):
            committed(name, commit)
    if lightgbm.__version__ != spec['lightgbm_version']:
        raise ValueError('Unregistered LightGBM version')
    return spec, commit


def training_panel(universe, source_bars, benchmark, cfg, window):
    """Reuse original causal features on full prefixes, then rank ALL cross-sectional rows."""
    cutoff = pd.Timestamp(window['label_cutoff'])
    benchmark = benchmark.loc[benchmark.date.le(cutoff)].copy()
    pieces, columns = [], None
    for symbol, bars in source_bars:
        bars = bars.loc[bars.date.le(cutoff)].copy()
        one = universe.loc[universe.symbol.eq(symbol)]
        panel, fc, _ = prepare(one, {symbol: bars, 'sh000300': benchmark}, cfg)
        if columns is not None and columns != fc:
            raise ValueError('Inconsistent features')
        columns = fc
        pieces.append(panel.loc[panel.date.between(window['train_start'], window['train_end'])].copy())
    panel = pd.concat(pieces, ignore_index=True).sort_values(['date', 'symbol']).reset_index(drop=True)
    # Per-symbol prepare ranks are not valid cross-sectional targets. Recompute before liquidity filtering.
    panel['target'] = panel.groupby('date').excess.rank(pct=True)-.5
    selected = panel.loc[panel.liq_ok & panel.target.notna()].copy().reset_index(drop=True)
    if selected.empty or selected[['date', 'symbol']].duplicated().any():
        raise ValueError('Empty or duplicate training rows')
    if selected.label_end.isna().any() or not selected.label_end.le(cutoff).all():
        raise ValueError('Unmatured training labels')
    if not selected.entry_date.gt(selected.date).all():
        raise ValueError('Noncausal entry date')
    return selected, columns


def ranking_arrays(panel, features):
    panel = panel.sort_values(['date', 'symbol']).reset_index(drop=True).copy()
    if panel.empty or panel[['date', 'symbol']].duplicated().any():
        raise ValueError('Invalid ranking identities')
    if not np.isfinite(panel.excess.to_numpy()).all():
        raise ValueError('Nonfinite training outcomes')
    # Five ordinal relevance grades. Average ranks preserve ties; no code-based outcome tie break.
    percentile = panel.groupby('date').excess.rank(method='average', pct=True)
    labels = (np.ceil(5*percentile)-1).clip(0, 4).astype('int32').to_numpy()
    groups = panel.groupby('date', sort=False).size().to_numpy(dtype='int32')
    matrix = panel[features].astype('float32')
    if np.isinf(matrix.to_numpy()).any():
        raise ValueError('Infinite features')
    return panel, matrix, labels, groups


def verify_snapshot(spec):
    directory = ROOT/spec['snapshot']
    manifest = json.loads((directory/'manifest.json').read_text())
    if manifest['snapshot_fingerprint'] != spec['snapshot_fingerprint']:
        raise ValueError('Different historical snapshot')
    for name, digest in manifest['files'].items():
        if sha(directory/'bars'/name) != digest:
            raise ValueError('Changed historical bars: '+name)
    universe = pd.read_csv(directory/'frozen_universe.csv', dtype={'symbol': str})
    if len(universe) != spec['training_universe_count'] or universe.symbol.duplicated().any():
        raise ValueError('Changed training universe')
    if set(manifest['files']) != {s+'.csv' for s in universe.symbol} | {'sh000300.csv'}:
        raise ValueError('Historical identity mismatch')
    return directory, universe


def train():
    spec, commit = load_spec()
    public, data = ROOT/PUB/'training', ROOT/DATA/'training'
    if public.exists() or data.exists():
        raise FileExistsError('Candidate training already reserved; do not overwrite or silently retry')
    public.mkdir(parents=True, exist_ok=False)
    data.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat()
    timer = time.monotonic()
    try:
        directory, universe = verify_snapshot(spec)
        read = lambda symbol: pd.read_csv(directory/'bars'/(symbol+'.csv'), parse_dates=['date'])
        # Stream one instrument at a time; keep its full causal prefix for rolling features and age.
        sources = ((s, read(s)) for s in universe.symbol)
        panel, features = training_panel(universe, sources, read('sh000300'), spec['data_config'], spec['window'])
        original = joblib.load(ROOT/spec['models']['asr'])
        if features != spec['features'] or features != original['features']:
            raise ValueError('Original feature schema changed')
        expected = spec['expected_training']
        if len(panel) != expected['rows'] or panel.date.nunique() != expected['dates']:
            raise ValueError('Training rows/dates differ from original frozen fold')
        actual_window = dict(train_start=str(panel.date.min().date()), train_end=str(panel.date.max().date()),
                             last_train_label=str(panel.label_end.max().date()))
        if actual_window != expected['window']:
            raise ValueError('Training time boundary mismatch')
        panel, matrix, labels, groups = ranking_arrays(panel, features)
        panel['relevance'] = labels
        panel.to_parquet(data/'training_panel.parquet', index=False)
        # Technical input parity: refit the original recipe on historical training rows only.
        # No new evaluation labels or prices are used, and the original weight file is untouched.
        reference = original['model'].__class__(**original['model'].get_params())
        reference.fit(matrix, panel.target)
        if reference.booster_.dump_model()['tree_info'] != original['model'].booster_.dump_model()['tree_info']:
            raise ValueError('Original training trees not reproduced; investigate inputs before candidate fitting')
        # No eval_set, early stopping, grid search, historical OOS scores or outcome-based selection.
        model = LGBMRanker(**spec['ranker_parameters'])
        model.fit(matrix, labels, group=groups, eval_at=[spec['top_k']])
        bundle = dict(model=model, features=features, candidate_id=spec['candidate_id'],
                      registration_commit=commit, spec_sha256=sha(ROOT/SPEC), diagnostic_only=True)
        joblib.dump(bundle, data/'candidate.joblib')
        model.booster_.save_model(str(public/'candidate.txt'))
        group_table = panel.groupby('date').agg(rows=('symbol', 'size'), grades=('relevance', 'nunique'))
        group_table.to_csv(public/'groups.csv')
        identities = panel[['date', 'symbol']].to_csv(index=False).encode()
        manifest = dict(candidate_id=spec['candidate_id'], status='TRAINED_UNVALIDATED_PAPER_ONLY',
            started_at=started, finished_at=datetime.now(timezone.utc).isoformat(),
            elapsed_seconds=time.monotonic()-timer, registration_commit=commit, spec_sha256=sha(ROOT/SPEC),
            historical_universe_count=len(universe), training_rows=len(panel), training_dates=len(groups),
            features=features, actual_window=actual_window, training_identity_sha256=hashlib.sha256(identities).hexdigest(),
            constant_grade_groups=int(group_table.grades.eq(1).sum()),
            relevance_counts={str(k): int(v) for k, v in pd.Series(labels).value_counts().sort_index().items()},
            parameters=model.get_params(), model_file=str((data/'candidate.joblib').relative_to(ROOT)),
            original_training_tree_parity=True,
            output_sha256={str(p.relative_to(ROOT)): sha(p) for p in [data/'candidate.joblib',
                data/'training_panel.parquet', public/'candidate.txt', public/'groups.csv']},
            historical_st_complete=False, pit_complete=False, parameter_search=False,
            original_models_modified=False, training_ndcg_is_oos_performance=False,
            qualified_win_rate=None, whole_history_net_metrics=None)
        write_new(public/'manifest.json', manifest)
        print(json.dumps({k: v for k, v in manifest.items() if k not in ['features', 'parameters', 'output_sha256']}, ensure_ascii=False, indent=2))
        return manifest
    except Exception as exc:
        write_new(public/'failure.json', dict(started_at=started, failed_at=datetime.now(timezone.utc).isoformat(),
            error=type(exc).__name__+': '+str(exc), registration_commit=commit))
        raise


def score():
    spec, commit = load_spec()
    source = spec['diagnostic_source']
    now = datetime.now(timezone.utc)
    current_session(source['signal_date'], now)
    training_path = PUB+'/training/manifest.json'
    committed(training_path)
    training = json.loads((ROOT/training_path).read_text())
    if training['spec_sha256'] != sha(ROOT/SPEC) or training['registration_commit'] != commit:
        raise ValueError('Different candidate training rules')
    for name, digest in training['output_sha256'].items():
        if sha(ROOT/name) != digest:
            raise ValueError('Changed trained candidate: '+name)
    matrix = pd.read_parquet(ROOT/source['features'])
    columns = spec['features']
    if len(matrix) != source['candidates'] or not matrix.date.eq(source['signal_date']).all():
        raise ValueError('Different diagnostic date or denominator')
    if matrix.symbol.duplicated().any() or not matrix.symbol.map(main_board).all():
        raise ValueError('Invalid diagnostic identities')
    if any(matrix[c].dtype != np.dtype('float32') for c in columns):
        raise ValueError('Changed feature precision')
    bundles = {name: joblib.load(ROOT/path) for name, path in spec['models'].items()}
    bundles['asr_ranker_v58'] = joblib.load(ROOT/training['model_file'])
    if any(b['features'] != columns for b in bundles.values()):
        raise ValueError('Different model features')
    rankings = score_same_input(matrix, bundles)
    for name, path in source['original_rankings'].items():
        original = pd.read_csv(ROOT/path)
        if original.symbol.tolist() != rankings[name].symbol.tolist():
            raise ValueError('Original model ranking not reproduced')
        np.testing.assert_allclose(original.score, rankings[name].score, rtol=1e-12, atol=1e-14)
    current_session(source['signal_date'], datetime.now(timezone.utc))
    target = ROOT/PUB/'diagnostic'/source['signal_date']
    target.mkdir(parents=True, exist_ok=False)
    result = dict(candidate_id=spec['candidate_id'], signal_date=source['signal_date'],
        generated_at=datetime.now(timezone.utc).isoformat(), registration_commit=commit,
        spec_sha256=sha(ROOT/SPEC), status='PAPER_ONLY_BLOCKED',
        scope='LATE_GENERATED_SOURCE_AVAILABLE_SUBSET_DIAGNOSTIC', counts_as_primary_complete_cohort=False,
        new_market_data_requests=0, source_available_candidates=len(matrix),
        original_requested=3052, original_source_failed=1713,
        features_sha256=sha(ROOT/source['features']), training_manifest_sha256=sha(ROOT/training_path),
        original_rankings_reproduced=True, model_promoted=False, future_returns_observed=False,
        qualified_win_rate=None, whole_history_net_metrics=None, rankings={}, top20_overlap={})
    for name, ranking in rankings.items():
        path = target/(name+'_ranking.csv')
        ranking.to_csv(path, index=False)
        ranking.head(spec['top_k']).to_csv(target/(name+'_top20.csv'), index=False)
        result['rankings'][name] = dict(file=str(path.relative_to(ROOT)), sha256=sha(path),
            model_sha256=sha(ROOT/(training['model_file'] if name == 'asr_ranker_v58' else spec['models'][name])))
    names = list(rankings)
    for i, left in enumerate(names):
        for right in names[i+1:]:
            result['top20_overlap'][left+'__'+right] = len(set(rankings[left].symbol.head(spec['top_k'])) &
                                                       set(rankings[right].symbol.head(spec['top_k'])))
    write_new(target/'record.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['train', 'score'])
    args = parser.parse_args()
    train() if args.command == 'train' else score()
