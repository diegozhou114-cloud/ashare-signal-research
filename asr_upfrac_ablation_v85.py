"""One fixed feature ablation; training-prefix parity and source sensitivity only."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import joblib
import lightgbm
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
SPEC = ROOT / 'research/asr_v85_upfrac_ablation.json'
REMOVED = [f'upfrac_{w}' for w in (5, 10, 20, 60, 120)]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def committed(path, commit='HEAD'):
    if path.read_bytes() != subprocess.check_output(
            ['git', 'show', commit + ':' + str(path.relative_to(ROOT))], cwd=ROOT):
        raise ValueError('Unsealed input: ' + str(path))


def load_spec():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(SPEC.relative_to(ROOT))],
                                     cwd=ROOT, text=True).strip()
    committed(SPEC, commit)
    spec = json.loads(SPEC.read_text())
    for path, digest in spec['frozen_sha256'].items():
        if sha(ROOT / path) != digest:
            raise ValueError('Changed registered input: ' + path)
    if lightgbm.__version__ != spec['lightgbm_version']:
        raise ValueError('Different LightGBM version')
    return spec, commit


def ablation_columns(features):
    if len(features) != 66 or len(set(features)) != 66 or any(c not in features for c in REMOVED):
        raise ValueError('Original 66-feature schema required')
    selected = [c for c in features if c not in REMOVED]
    if len(selected) != 61 or any(c.startswith('upfrac_') for c in selected):
        raise ValueError('Unexpected ablation schema')
    return selected


def validate_training(panel, spec):
    expected = spec['expected_training']
    if len(panel) != expected['rows'] or panel.date.nunique() != expected['dates']:
        raise ValueError('Training population changed')
    if panel[['date', 'symbol']].duplicated().any():
        raise ValueError('Duplicate training identities')
    if not panel[['date', 'symbol']].equals(panel.sort_values(['date', 'symbol'])[['date', 'symbol']]):
        raise ValueError('Training order changed')
    actual = dict(train_start=str(panel.date.min().date()), train_end=str(panel.date.max().date()),
                  last_train_label=str(panel.label_end.max().date()))
    if actual != expected['window'] or panel.label_end.isna().any():
        raise ValueError('Training time boundaries changed')
    if not (panel.entry_date.gt(panel.date) & panel.label_end.gt(panel.entry_date)).all():
        raise ValueError('Noncausal training clock')
    if not panel.liq_ok.all() or not np.isfinite(panel.target).all():
        raise ValueError('Invalid training eligibility or target')
    identity = hashlib.sha256(panel[['date', 'symbol']].to_csv(index=False).encode()).hexdigest()
    if identity != expected['identity_sha256']:
        raise ValueError('Training identities changed')
    return actual


def train():
    spec, commit = load_spec()
    data, public = ROOT / spec['training_data'], ROOT / spec['training_report']
    if data.exists() or public.exists():
        raise FileExistsError('Exclusive training directories already reserved')
    data.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    started, timer = datetime.now(timezone.utc).isoformat(), time.monotonic()
    try:
        panel = pd.read_parquet(ROOT / spec['training_panel'])
        window = validate_training(panel, spec)
        original = joblib.load(ROOT / spec['models']['asr'])
        features = original['features']
        if features != spec['original_features'] or original['model'].get_params() != spec['regression_parameters']:
            raise ValueError('Original model recipe changed')
        selected = ablation_columns(features)
        if selected != spec['candidate_features']:
            raise ValueError('Candidate schema changed')
        matrix = panel[features].astype('float32')
        if np.isinf(matrix.to_numpy()).any():
            raise ValueError('Infinite training feature')
        # Reproduce original fitted trees before the one declared ablation fit.
        reference = original['model'].__class__(**spec['regression_parameters'])
        reference.fit(matrix, panel.target)
        tree_parity = reference.booster_.dump_model()['tree_info'] == original['model'].booster_.dump_model()['tree_info']
        if not tree_parity:
            raise ValueError('Original training trees not reproduced')
        model = original['model'].__class__(**spec['regression_parameters'])
        model.fit(matrix[selected], panel.target)
        bundle = dict(model=model, features=selected, candidate_id=spec['candidate_id'],
                      registration_commit=commit, protocol_sha256=sha(SPEC), diagnostic_only=True)
        joblib.dump(bundle, data / 'candidate.joblib')
        model.booster_.save_model(str(public / 'candidate.txt'))
        manifest = dict(candidate_id=spec['candidate_id'], status='TRAINED_UNVALIDATED_PAPER_ONLY',
            started_at=started, finished_at=datetime.now(timezone.utc).isoformat(),
            elapsed_seconds=time.monotonic() - timer, registration_commit=commit, protocol_sha256=sha(SPEC),
            training_panel_sha256=sha(ROOT / spec['training_panel']), training_rows=len(panel),
            training_dates=int(panel.date.nunique()), training_universe_count=599, actual_window=window,
            training_identity_sha256=spec['expected_training']['identity_sha256'],
            features=selected, removed_features=REMOVED, parameters=model.get_params(),
            original_training_tree_parity=tree_parity, parity_refits=1, candidate_fits=1,
            model_file=str((data / 'candidate.joblib').relative_to(ROOT)),
            output_sha256={str(p.relative_to(ROOT)): sha(p) for p in [data / 'candidate.joblib', public / 'candidate.txt']},
            historical_st_complete=False, historical_PIT_complete=False, parameter_search=False,
            new_account_replays=0, model_promoted=False, qualified_win_rate=None, whole_history_net_metrics=None)
        save(public / 'manifest.json', manifest)
        print(json.dumps({k: manifest[k] for k in ['candidate_id', 'training_rows', 'training_dates',
            'actual_window', 'elapsed_seconds', 'original_training_tree_parity', 'candidate_fits']}))
    except Exception as error:
        save(public / 'failure.json', dict(error=type(error).__name__ + ': ' + str(error), started_at=started,
                                         failed_at=datetime.now(timezone.utc).isoformat()))
        raise


def source_diagnostic():
    spec, commit = load_spec()
    manifest_path = ROOT / spec['training_report'] / 'manifest.json'
    committed(manifest_path)
    manifest = json.loads(manifest_path.read_text())
    if manifest['registration_commit'] != commit or manifest['protocol_sha256'] != sha(SPEC):
        raise ValueError('Different training contract')
    for path, digest in manifest['output_sha256'].items():
        if sha(ROOT / path) != digest:
            raise ValueError('Changed candidate weight')
    old = json.loads((ROOT / spec['source_summary']).read_text())
    panels = {name: pd.read_parquet(ROOT / item['file']) for name, item in old['panels'].items()}
    identities = None
    for frame in panels.values():
        if len(frame) != spec['diagnostic_candidates'] or not frame.date.eq(spec['diagnostic_date']).all():
            raise ValueError('Changed diagnostic scope')
        if frame.symbol.duplicated().any():
            raise ValueError('Duplicate diagnostic identity')
        if identities is not None and not identities.equals(frame.symbol):
            raise ValueError('Unpaired source identities')
        if any(frame[c].dtype != np.dtype('float32') for c in spec['original_features']):
            raise ValueError('Different feature precision')
        identities = frame.symbol
    bundles = {name: joblib.load(ROOT / path) for name, path in spec['models'].items()}
    bundles[spec['candidate_id']] = joblib.load(ROOT / manifest['model_file'])
    public = ROOT / spec['diagnostic_report']
    public.mkdir(parents=True, exist_ok=False)
    rankings, comparisons = {}, {}
    for model_name, bundle in bundles.items():
        expected = spec['candidate_features'] if model_name == spec['candidate_id'] else spec['original_features']
        if bundle['features'] != expected:
            raise ValueError('Model feature schema changed')
        predictions, ordered = {}, {}
        for source, frame in panels.items():
            scores = np.asarray(bundle['model'].predict(frame[bundle['features']]), dtype=float)
            if not np.isfinite(scores).all():
                raise ValueError('Invalid scores')
            ranking = frame[['date', 'symbol']].assign(score=scores).sort_values(
                ['score', 'symbol'], ascending=[False, True]).reset_index(drop=True)
            key = model_name + '__' + source
            if model_name in spec['models']:
                prior = pd.read_csv(ROOT / old['rankings'][key]['file'])
                if prior.symbol.tolist() != ranking.symbol.tolist():
                    raise ValueError('Original ranking not reproduced: ' + key)
                np.testing.assert_allclose(prior.score, ranking.score, rtol=1e-14, atol=1e-14)
            path = public / (key + '_ranking.csv')
            with path.open('x') as stream:
                ranking.to_csv(stream, index=False, lineterminator='\n')
            rankings[key] = dict(file=str(path.relative_to(ROOT)), sha256=sha(path))
            predictions[source], ordered[source] = scores, ranking
        left, right = predictions['sina_reference'], predictions['baostock_historical']
        a, b = ordered['sina_reference'], ordered['baostock_historical']
        comparisons[model_name] = dict(candidates=len(left), changed_scores=int(np.count_nonzero(left != right)),
            max_absolute_score_difference=float(np.max(np.abs(left - right))),
            source_score_spearman=float(pd.Series(left).corr(pd.Series(right), method='spearman')),
            changed_rank_positions=int(np.count_nonzero(a.symbol.to_numpy() != b.symbol.to_numpy())),
            top20_overlap=len(set(a.symbol.head(20)) & set(b.symbol.head(20))),
            predictive_rank_ic=None, trading_win_rate=None)
    result = dict(phase='v85-frozen-four-model-source-sensitivity-not-return-validation',
        generated_at=datetime.now(timezone.utc).isoformat(), registration_commit=commit, protocol_sha256=sha(SPEC),
        training_manifest_sha256=sha(manifest_path), candidate_id=spec['candidate_id'],
        candidate_fits=1, original_three_rankings_reproduced=True, diagnostic_date=spec['diagnostic_date'],
        candidates_per_source=spec['diagnostic_candidates'], comparisons=comparisons, rankings=rankings,
        diagnostic_cases_not_performance_samples=True, new_http_requests=0, new_signal_days=0,
        new_account_replays=0, factor_replacement_qualified=False, model_promoted=False,
        qualified_win_rate=None, whole_history_net_metrics=None)
    save(public / 'summary.json', result)
    print(json.dumps(comparisons, indent=2))


if __name__ == '__main__':
    if sys.argv[1:] == ['train']:
        train()
    elif sys.argv[1:] == ['diagnose']:
        source_diagnostic()
    else:
        raise SystemExit('Usage: asr_upfrac_ablation_v85.py train|diagnose')
