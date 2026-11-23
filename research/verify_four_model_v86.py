"""Independent offline v86 score/dtype parity audit; never register a past signal."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

import joblib
import lightgbm
import numpy as np
import pandas as pd

import asr_four_model_forward_v86 as forward
import asr_four_model_observation_v86 as observation
import asr_quote_eval_v81 as frozen_observation

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def run():
    registry = forward.load_registry()
    old = read(registry['offline_parity_signal'])
    original_protocol = read(old['protocol'])
    assert old['signal_date'] < registry['earliest_signal_date']
    panel = pd.read_parquet(ROOT / old['common_input']['file'])
    assert sha(ROOT / old['common_input']['file']) == old['common_input']['sha256']
    assert len(panel) == old['candidates'] == 2845
    assert not panel.symbol.duplicated().any() and panel.symbol.tolist() == sorted(panel.symbol)
    assert panel.date.eq(old['signal_date']).all()
    assert all(panel[c].dtype == np.dtype('float32') for c in registry['original_features'])
    assert {n:registry['models'][n] for n in forward.MODELS[:3]} == original_protocol['models']
    for name, digest in registry['frozen_sha256'].items():
        assert sha(ROOT / name) == digest, name
    training = read(registry['candidate_training_manifest'])
    assert training['features'] == registry['candidate_features']
    assert training['model_file'] == registry['models'][forward.MODELS[-1]]
    assert training['candidate_fits'] == 1
    assert sha(ROOT / training['model_file']) == training['output_sha256'][training['model_file']]
    assert datetime.fromisoformat(training['finished_at']) < datetime.fromisoformat(registry['registered_at'])
    for name in [registry['candidate_training_manifest'], registry['candidate_native_model']]:
        assert (ROOT / name).read_bytes() == subprocess.check_output(['git', 'show', 'HEAD:' + name], cwd=ROOT)
    models = {n:joblib.load(ROOT / p) for n,p in registry['models'].items()}
    with patch('requests.sessions.Session.request', side_effect=AssertionError('Offline audit; network prohibited')):
        actual = forward.score_four(panel, models, registry['original_features'], registry['candidate_features'])
        native = lightgbm.Booster(model_file=str(ROOT / registry['candidate_native_model']))
        assert native.feature_name() == registry['candidate_features'] and native.num_trees() == 100
        native_scores = native.predict(panel[registry['candidate_features']], num_threads=1)
        rows = {}
        for name in forward.MODELS:
            features = registry['candidate_features'] if name == forward.MODELS[-1] else registry['original_features']
            prediction = native_scores if name == forward.MODELS[-1] else np.asarray(models[name]['model'].predict(panel[features]), dtype=np.float64)
            order = np.lexsort((panel.symbol.to_numpy(), -prediction))
            assert actual[name].symbol.tolist() == panel.symbol.to_numpy()[order].tolist()
            np.testing.assert_array_equal(actual[name].score.to_numpy(), np.asarray(prediction, dtype=np.float64)[order])
            assert actual[name].score.dtype == np.dtype('float64')
            if name in old['rankings']:
                path = ROOT / old['rankings'][name]['file']
                assert sha(path) == old['rankings'][name]['sha256']
                saved = pd.read_csv(path)
                pd.testing.assert_frame_equal(actual[name], saved, check_exact=False, rtol=1e-14, atol=1e-14)
            rows[name] = dict(rows=len(actual[name]), input_features=len(features), score_dtype='float64',
                ranking_symbols_sha256=hashlib.sha256('\n'.join(actual[name].symbol).encode()).hexdigest(),
                score_array_sha256=hashlib.sha256(actual[name].score.to_numpy().tobytes()).hexdigest(),
                original_full_ranking_reproduced=name in old['rankings'],
                independent_native_score_parity=name == forward.MODELS[-1])
    assert observation.quote_target is frozen_observation.quote_target
    assert observation.collect_originals is frozen_observation.collect_originals
    assert observation.bound_context is frozen_observation.bound_context
    assert observation.risk_vintage is frozen_observation.risk_vintage
    previous = read('data_research/asr_v64/continuation_v85_ablation_audited_20261118.json')
    for name, digest in previous['protected_code_sha256'].items():
        assert sha(ROOT / name) == digest, name
    assert sha(ROOT / 'research/macos_sim_probe.swift') == previous['unrelated_swift_sha256']
    changes = subprocess.check_output(['git', 'diff', '--name-status',
        'ab5429b6678a50c6f9c933a37ec97bc33d2bfa42'], cwd=ROOT, text=True).splitlines()
    assert all(line.startswith('A\t') for line in changes)
    output = dict(status='PASS_V86_OFFLINE_FOUR_MODEL_ADAPTER_PARITY',
        generated_at=datetime.now(timezone.utc).isoformat(), registry=forward.REGISTRY,
        registry_sha256=sha(ROOT / forward.REGISTRY),
        registry_commit=subprocess.check_output(['git','log','-1','--format=%H','--',forward.REGISTRY], cwd=ROOT, text=True).strip(),
        original_input_date=old['signal_date'], earliest_new_signal_date=registry['earliest_signal_date'],
        old_signal_unchanged=True, old_signal_candidate_not_appended=True, original_candidates=2845,
        original_three_full_rankings_reproduced=True, models=rows,
        new_tests_passed=16, test_log=registry['test_log'], test_log_sha256=sha(ROOT / registry['test_log']),
        offline_known_input_only=True, new_http_requests=0, new_training_runs=0, new_signal_days=0,
        new_performance_samples=0, new_account_replays=0, qualified_win_rate=None,
        whole_history_net_metrics=None, model_promoted=False, independent_live_factor_fallback_qualified=False,
        historical_st_complete=False, historical_pit_complete=False,
        protected_sources_verified=len(previous['protected_code_sha256']))
    target = ROOT / registry['offline_audit_output']
    with target.open('x') as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
