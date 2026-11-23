"""Independent artifact, training-boundary, native-weight and paired-source audit."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import joblib
import lightgbm
import numpy as np
import pandas as pd
from scipy.stats import rankdata

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / 'research/asr_v85_upfrac_ablation.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def run():
    spec = json.loads(SPEC.read_text())
    training_path = ROOT / spec['training_report'] / 'manifest.json'
    result_path = ROOT / spec['diagnostic_report'] / 'summary.json'
    training, result = json.loads(training_path.read_text()), json.loads(result_path.read_text())
    assert result['protocol_sha256'] == training['protocol_sha256'] == sha(SPEC)
    assert result['registration_commit'] == training['registration_commit']
    assert SPEC.read_bytes() == subprocess.check_output(['git', 'show', training['registration_commit'] +
        ':research/asr_v85_upfrac_ablation.json'], cwd=ROOT)
    for path, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / path) == digest, path
    for path, digest in training['output_sha256'].items():
        assert sha(ROOT / path) == digest, path
    # Require a training seal ancestor predating this diagnostic; no backdated signal registration.
    seal = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--',
        str(training_path.relative_to(ROOT))], cwd=ROOT, text=True).strip()
    assert training_path.read_bytes() == subprocess.check_output(['git', 'show', seal + ':' +
        str(training_path.relative_to(ROOT))], cwd=ROOT)
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', training['registration_commit'], seal], cwd=ROOT).returncode == 0
    assert datetime.fromisoformat(training['finished_at']) < datetime.fromisoformat(result['generated_at'])
    assert result['training_manifest_sha256'] == sha(training_path)
    assert training['candidate_fits'] == result['candidate_fits'] == 1 and training['parity_refits'] == 1
    assert training['original_training_tree_parity']  # Execution receipt; no extra refit in this audit.
    panel = pd.read_parquet(ROOT / spec['training_panel'])
    assert sha(ROOT / spec['training_panel']) == training['training_panel_sha256']
    assert len(panel) == training['training_rows'] == spec['expected_training']['rows'] == 293284
    assert panel.date.nunique() == training['training_dates'] == 504
    assert not panel[['date', 'symbol']].duplicated().any()
    assert panel[['date', 'symbol']].equals(panel.sort_values(['date', 'symbol'])[['date', 'symbol']])
    assert panel.entry_date.gt(panel.date).all() and panel.label_end.gt(panel.entry_date).all()
    assert panel.label_end.notna().all() and panel.label_end.le('2026-06-30').all()
    window = dict(train_start=str(panel.date.min().date()), train_end=str(panel.date.max().date()),
                  last_train_label=str(panel.label_end.max().date()))
    assert window == training['actual_window'] == spec['expected_training']['window']
    identity = hashlib.sha256(panel[['date', 'symbol']].to_csv(index=False).encode()).hexdigest()
    assert identity == training['training_identity_sha256'] == spec['expected_training']['identity_sha256']
    assert np.isfinite(panel.target).all() and panel.liq_ok.all()
    removed = ['upfrac_' + str(w) for w in (5, 10, 20, 60, 120)]
    features = [c for c in spec['original_features'] if c not in removed]
    assert features == spec['candidate_features'] == training['features'] and len(features) == 61
    assert removed == spec['removed_features'] == training['removed_features']
    candidate = joblib.load(ROOT / training['model_file'])
    assert candidate['features'] == features
    assert candidate['model'].get_params() == training['parameters'] == spec['regression_parameters']
    assert candidate['registration_commit'] == training['registration_commit']
    native = lightgbm.Booster(model_file=str(ROOT / spec['training_report'] / 'candidate.txt'))
    assert native.feature_name() == features and native.num_feature() == 61 and native.num_trees() == 100
    assert len(native.dump_model()['tree_info']) == 100
    matrix = panel[features].astype('float32')
    np.testing.assert_array_equal(native.predict(matrix, num_threads=1), candidate['model'].predict(matrix))
    source = read(spec['source_summary'])
    panels = {name: pd.read_parquet(ROOT / record['file']) for name, record in source['panels'].items()}
    assert set(panels) == {'sina_reference', 'baostock_historical'}
    assert panels['sina_reference'].symbol.tolist() == panels['baostock_historical'].symbol.tolist()
    models = {name: joblib.load(ROOT / path) for name, path in spec['models'].items()}
    models[spec['candidate_id']] = candidate
    metrics, ordered = {}, {}
    for name, bundle in models.items():
        arrays, ranks = {}, {}
        for vendor, frame in panels.items():
            assert len(frame) == spec['diagnostic_candidates'] == 2858
            assert frame.date.eq(spec['diagnostic_date']).all() and not frame.symbol.duplicated().any()
            assert all(frame[c].dtype == np.dtype('float32') for c in spec['original_features'])
            prediction = np.asarray(native.predict(frame[features], num_threads=1) if name ==
                spec['candidate_id'] else bundle['model'].predict(frame[bundle['features']]), dtype=float)
            assert np.isfinite(prediction).all()
            if name == spec['candidate_id']:
                np.testing.assert_array_equal(prediction, bundle['model'].predict(frame[features]))
            keys = frame.symbol.to_numpy()
            order = np.lexsort((keys, -prediction))
            item = result['rankings'][name + '__' + vendor]
            assert sha(ROOT / item['file']) == item['sha256']
            ranking = pd.read_csv(ROOT / item['file'])
            assert ranking.symbol.tolist() == keys[order].tolist()
            np.testing.assert_allclose(ranking.score, prediction[order], rtol=1e-14, atol=1e-14)
            if name in spec['models']:
                old = pd.read_csv(ROOT / source['rankings'][name + '__' + vendor]['file'])
                assert ranking.symbol.tolist() == old.symbol.tolist()
                np.testing.assert_allclose(old.score, prediction[order], rtol=1e-14, atol=1e-14)
            arrays[vendor], ranks[vendor] = prediction, keys[order]
        left, right = arrays['sina_reference'], arrays['baostock_historical']
        a, b = ranks['sina_reference'], ranks['baostock_historical']
        actual = dict(candidates=len(left), changed_scores=int(np.count_nonzero(left != right)),
            max_absolute_score_difference=float(np.abs(left - right).max()),
            source_score_spearman=float(np.corrcoef(rankdata(left), rankdata(right))[0, 1]),
            changed_rank_positions=int(np.count_nonzero(a != b)), top20_overlap=len(set(a[:20]) & set(b[:20])),
            predictive_rank_ic=None, trading_win_rate=None)
        claimed = result['comparisons'][name]
        for key, value in actual.items():
            if key == 'source_score_spearman':
                assert abs(value - claimed[key]) < 1e-14
            else:
                assert value == claimed[key], (name, key)
        metrics[name], ordered[name] = actual, ranks
    overlaps = {name: len(set(ordered['asr']['sina_reference'][:20]) &
        set(ordered[name]['sina_reference'][:20])) for name in models}
    assert result['new_http_requests'] == result['new_signal_days'] == result['new_account_replays'] == 0
    assert result['qualified_win_rate'] is result['whole_history_net_metrics'] is None
    assert not result['model_promoted'] and not result['factor_replacement_qualified']
    report = dict(status='PASS_61_FEATURE_ABLATION_ARTIFACTS_AND_FOUR_MODEL_SOURCE_DIAGNOSTIC',
        verified_at=datetime.now(timezone.utc).isoformat(), verifier_sha256=sha(Path(__file__)),
        training_manifest_sha256=sha(training_path), diagnostic_summary_sha256=sha(result_path),
        training_seal_commit=seal, training_rows_checked=293284, training_dates_checked=504,
        training_target_scope='Reused old audited v58 training targets, not newly certified account outcomes.',
        original_tree_parity_scope='Required by frozen trainer; execution receipt checked, not independently refit here.',
        candidate_native_training_predictions_exact=True, original_six_rankings_reproduced=True,
        original_three_models_unchanged=True, metrics=metrics,
        top20_overlap_with_original_asr_on_sina=overlaps,
        diagnostic_slices=1, new_performance_labels=0, new_signal_days=0, new_candidate_fits_in_audit=0,
        qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False,
        independent_live_factor_fallback_qualified=False)
    path = ROOT / spec['diagnostic_report'] / 'ablation_audit.json'
    with path.open('x') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print(report['status'])
    print(json.dumps(dict(metrics=metrics, top20_overlap_with_original_asr_on_sina=overlaps), indent=2))


if __name__ == '__main__':
    run()
