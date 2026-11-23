"""Independent label arithmetic, exported-weight parity and preserved-history checks."""
import hashlib
import json
from pathlib import Path
import sys

import joblib
import lightgbm
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_ranker_candidate_v58 import load_spec, sha, write_new, committed


def run():
    spec, commit = load_spec()
    pub = ROOT/'reports_v3/asr_v58'
    manifest = json.loads((pub/'training/manifest.json').read_text())
    for name, digest in manifest['output_sha256'].items():
        assert sha(ROOT/name) == digest, name
    assert manifest['registration_commit'] == commit and manifest['original_training_tree_parity']
    panel = pd.read_parquet(ROOT/'data_research/asr_v58/training/training_panel.parquet')
    assert len(panel) == 293284 and panel.date.nunique() == 504
    assert panel.date.min() == pd.Timestamp('2024-05-23') and panel.date.max() == pd.Timestamp('2026-06-22')
    assert panel.label_end.max() == pd.Timestamp('2026-06-30')
    ids = hashlib.sha256(panel[['date','symbol']].to_csv(index=False).encode()).hexdigest()
    assert ids == manifest['training_identity_sha256']
    for _, group in panel.groupby('date'):
        # Independent midranks from counts of strictly smaller/equal outcomes, without pandas.rank.
        _, inverse, counts = np.unique(group.excess.to_numpy(), return_inverse=True, return_counts=True)
        smaller = np.cumsum(counts)-counts
        midrank = smaller+(counts+1)/2
        expected = np.minimum(4, np.maximum(0, np.ceil(5*midrank[inverse]/len(group))-1)).astype('int32')
        np.testing.assert_array_equal(expected, group.relevance.to_numpy())
    table = pd.read_csv(pub/'training/groups.csv')
    np.testing.assert_array_equal(table.rows, panel.groupby('date').size().to_numpy())
    assert int(table.rows.sum()) == len(panel)
    weights = joblib.load(ROOT/manifest['model_file'])
    native = lightgbm.Booster(model_file=str(pub/'training/candidate.txt'))
    matrix = pd.read_parquet(ROOT/spec['diagnostic_source']['features'])
    np.testing.assert_allclose(native.predict(matrix[spec['features']]),
        weights['model'].predict(matrix[spec['features']]), rtol=0, atol=0)
    for key, value in spec['ranker_parameters'].items():
        assert manifest['parameters'][key] == value, key
    initial = json.loads((pub/'diagnostic/2026-11-13/record.json').read_text())
    assert initial['original_rankings_reproduced'] and initial['source_available_candidates'] == 1252
    for row in initial['rankings'].values():assert sha(ROOT/row['file']) == row['sha256']
    old = json.loads((ROOT/'reports_v3/asr_v57/preservation_verification.json').read_text())['checked_sha256']
    for name, digest in old.items():assert sha(ROOT/name) == digest, name
    for p in (ROOT/'reports_v3/asr_v57').rglob('*'):
        if p.is_file():committed(str(p.relative_to(ROOT)))
    records = list((pub/'comparison/signals').glob('*/record.json'))
    evaluations = list((pub/'comparison/evaluations').glob('*/evaluation.json'))
    assert len(records) == len(evaluations) == 1
    record = json.loads(records[0].read_text());evaluation = json.loads(evaluations[0].read_text())
    assert not record['counts_as_primary_complete_cohort'] and record['candidates'] == 1252
    for row in record['rankings'].values():
        assert sha(ROOT/row['file']) == row['sha256']
        committed(row['file'])
    assert evaluation['signals'][0]['quoted_targets_ready'] == 0
    for metrics in evaluation['signals'][0]['quote_prediction_diagnostics']['models'].values():
        assert metrics['top_k_mean_hfq_quote_return'] is None
        assert metrics['top_k_positive_hfq_quote_fraction'] is None
        assert metrics['all_candidate_spearman'] is None
    log = (pub/'comparison_preregister_test_log.txt').read_text()
    assert 'Ran 286 tests' in log and '\nOK\n' in log
    result = dict(status='PASS_TRAINING_AND_THREE_MODEL_BRANCH_NOT_PERFORMANCE',
        candidate_id=spec['candidate_id'], training_registration_commit=commit,
        tests=286, new_synthetic_tests=27, training_rows_independently_regraded=len(panel), training_dates=504,
        training_original_tree_parity=True, exported_native_weight_predictions_exact=True,
        old_frozen_files_preserved=len(old), v57_publication_files_unchanged=True,
        common_diagnostic_candidates=1252, primary_cohorts=0, ready_quote_targets=0,
        original_models_preserved=True, model_promoted=False,
        qualified_win_rate=None, whole_history_net_metrics=None,
        verifier_sha256=sha(Path(__file__)))
    write_new(pub/'verification.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':run()
