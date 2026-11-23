"""Test the fixed v85 ablation in the original historical walk-forward folds."""
import argparse
from collections import Counter
import json

import joblib
import numpy as np
import pandas as pd

import asr_retrospective_v59 as base
from asr_eastmoney_pairs_v78 import ROOT, sha, utcnow, write_json
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed, read
from asr_upfrac_ablation_v85 import ablation_columns


def load(protocol):
    committed(protocol)
    spec = read(protocol)
    for name, digest in spec['frozen_sha256'].items():
        if sha(ROOT / name) != digest:
            raise ValueError('Changed experiment input: ' + name)
    historical, _ = base.load_spec()
    return spec, historical


def score(protocol):
    spec, historical = load(protocol)
    public, data = ROOT / spec['report_directory'], ROOT / spec['data_directory']
    data.mkdir(parents=True)
    public.mkdir(parents=True)
    train = read(historical['candidate_training_protocol'])
    directory, universe = base.verify_snapshot(train)
    bars = {s: pd.read_csv(directory / 'bars' / (s + '.csv'), parse_dates=['date']) for s in universe.symbol}
    bars['sh000300'] = pd.read_csv(directory / 'bars/sh000300.csv', parse_dates=['date'])
    panel, columns, _ = base.prepare(universe, bars, train['data_config'])
    del bars
    if columns != train['features']:
        raise ValueError('Original training features changed')
    selected = ablation_columns(columns)
    features = base.common_features(historical, columns)
    manifest = read(spec['baseline_scoring'])
    if sha(ROOT / manifest['scores_file']) != manifest['scores_sha256']:
        raise ValueError('Changed historical baseline scores')
    scores = pd.read_parquet(ROOT / manifest['scores_file'])
    pd.testing.assert_frame_equal(features[['date', 'symbol', 'asr', 'ridge']],
                                  scores[['date', 'symbol', 'asr', 'ridge']], check_exact=True)
    candidate = MODELS[-1]
    scores[candidate] = np.nan
    records = []
    original_v85 = joblib.load(ROOT / spec['sealed_v85_model'])
    for record in historical['folds']:
        fold_id, fold = record['key'], record['fold']
        original = joblib.load(ROOT / record['asr'])
        rows = base.training_rows(panel, fold)
        if (original['features'] != columns or not (rows.entry_date.gt(rows.date)
                & rows.label_end.gt(rows.entry_date)).all() or not np.isfinite(rows.target).all()):
            raise ValueError('Changed training schema or causal clock: ' + fold_id)
        matrix = rows[columns].astype('float32')
        params = original['model'].get_params()
        model_class = type(original['model'])
        model = model_class(**params).fit(matrix[selected], rows.target)
        last = fold_id == historical['folds'][-1]['key']
        if last and model.booster_.dump_model()['tree_info'] != original_v85['model'].booster_.dump_model()['tree_info']:
            raise ValueError('Last fold did not reproduce the registered v85 trees')
        mask = scores.date.between(fold['test_start'], fold['test_end'])
        if not mask.any() or scores.loc[mask, candidate].notna().any():
            raise ValueError('Empty or overlapping held-out fold: ' + fold_id)
        scores.loc[mask, candidate] = model.predict(features.loc[mask, selected])
        target = data / (fold_id + '.txt')
        model.booster_.save_model(str(target))
        information = dict(fold=fold_id, train_rows=len(rows), test_rows=int(mask.sum()),
                           train_end=fold['train_end'], last_train_label=fold['last_train_label'],
                           test_start=fold['test_start'], test_end=fold['test_end'],
                           model=str(target.relative_to(ROOT)), model_sha256=sha(target),
                           last_fold_tree_parity=last)
        records.append(information)
        write_json(public / (fold_id + '.json'), information)
        print(f'{fold_id}  train {len(rows)}  held out {mask.sum()}', flush=True)
    if not np.isfinite(scores[list(MODELS)].to_numpy()).all():
        raise ValueError('Missing or nonfinite out-of-fold scores')
    target = data / 'scores.parquet'
    scores.to_parquet(target, index=False)
    write_json(public / 'scoring.json', dict(protocol_sha256=sha(ROOT / protocol), generated_at=utcnow(), folds=records,
               scoring_rows=len(scores), scored_symbols=int(scores.symbol.nunique()),
               scoring_dates=int(scores.date.nunique()), original_columns=columns, candidate_columns=selected,
               scores=str(target.relative_to(ROOT)), scores_sha256=sha(target),
               untouched_holdout=False, parameter_search=False, qualified_win_rate=None))


def comparison(rows):
    ready = [row for row in rows if row['status'] == 'COMPLETE_FOUR_MODEL_TOP20_QUOTES']
    by_model = {}
    for model in MODELS:
        by_model[model] = dict(mean_quote_return=float(np.mean([r['means'][model] for r in ready])) if ready else None,
                              positive_quote_fraction=float(np.mean([r['positive'][model] for r in ready])) if ready else None)
    deltas = {model: float(np.mean([r['means'][MODELS[-1]] - r['means'][model] for r in ready])) if ready else None
              for model in MODELS[:-1]}
    return dict(scheduled_cohorts=len(rows), statuses=dict(Counter(r['status'] for r in rows)),
                complete_case_metrics=by_model, ablation_minus_baseline_mean_quote_return=deltas,
                qualified_win_rate=None, model_promoted=False)


def quotes(protocol):
    spec, historical = load(protocol)
    public = ROOT / spec['report_directory']
    committed(public / 'scoring.json')
    manifest = read(public / 'scoring.json')
    if manifest['protocol_sha256'] != sha(ROOT / protocol) or sha(ROOT / manifest['scores']) != manifest['scores_sha256']:
        raise ValueError('Scoring must be frozen before reading outcomes')
    baseline_quotes = read(spec['baseline_quotes'])
    if sha(ROOT / baseline_quotes['target_file']) != baseline_quotes['target_sha256']:
        raise ValueError('Changed historical quote targets')
    scores = pd.read_parquet(ROOT / manifest['scores'])
    targets = pd.read_parquet(ROOT / baseline_quotes['target_file'])
    pd.testing.assert_frame_equal(scores[['date', 'symbol']], targets[['date', 'symbol']], check_exact=True)
    if (scores[['date', 'symbol']].duplicated().any() or len(scores) != historical['canonical_score_rows']
            or not np.isfinite(scores[list(MODELS)].to_numpy()).all()):
        raise ValueError('Changed historical score identities')
    scores['quote'] = targets.hfq_open_return_5
    groups = {d: g for d, g in scores.groupby('date', sort=False)}
    sessions = pd.read_csv(ROOT / historical['benchmark'], usecols=['date'], parse_dates=['date']).date
    sessions = pd.DatetimeIndex(sessions[sessions.between(historical['evaluation_start'], historical['cutoff'])])
    rows = []
    for i in range(0, len(sessions), 5):
        day = sessions[i]
        row = dict(date=day.date().isoformat(), status='UNMATURED')
        rows.append(row)
        if i + 6 >= len(sessions):
            continue
        candidates = groups.get(day, scores.iloc[:0])
        top = {model: candidates.sort_values([model, 'symbol'], ascending=[False, True]).head(20) for model in MODELS}
        row['status'] = 'MISSING_TOP20_QUOTES'
        row['top20_observed'] = {model: int(data.quote.notna().sum()) for model, data in top.items()}
        if min(row['top20_observed'].values()) < 20:
            continue
        row.update(status='COMPLETE_FOUR_MODEL_TOP20_QUOTES',
                   means={model: float(data.quote.mean()) for model, data in top.items()},
                   positive={model: float(data.quote.gt(0).mean()) for model, data in top.items()})
    annual = {str(year): comparison([r for r in rows if r['date'].startswith(str(year))])
              for year in sorted({d.year for d in sessions})}
    report = dict(comparison(rows), status='HISTORICAL_H5_QUOTE_DIAGNOSTIC', generated_at=utcnow(),
                  start=sessions[0].date().isoformat(), end=sessions[-1].date().isoformat(),
                  phase='fixed_rolling_upfrac_ablation', annual=annual, cohorts=rows,
                  scoring_sha256=sha(public / 'scoring.json'), untouched_holdout=False,
                  net_returns_available=False)
    write_json(public / 'quote_comparison.json', report)
    print(json.dumps({k: v for k, v in report.items() if k not in ('cohorts', 'annual')}, ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('score', 'quotes'))
    parser.add_argument('protocol')
    args = parser.parse_args()
    {'score': score, 'quotes': quotes}[args.action](args.protocol)
