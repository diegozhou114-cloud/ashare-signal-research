"""Offline adapter tests, unchanged real rankings and real clock rejection."""
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import traceback
import unittest
from unittest.mock import patch

import joblib
import numpy as np
import pandas as pd

import asr_four_model_forward_v125 as capture
import asr_suspension_policy_v125 as policy

ROOT = Path(__file__).resolve().parents[1]


def read(name):
    return json.loads((ROOT / name).read_text())


def sha(name):
    return hashlib.sha256((ROOT / name).read_bytes()).hexdigest()


def write(path, value):
    with path.open('x') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False); handle.write('\n')


def verify(protocol):
    spec = read(protocol); capture.frozen.committed(ROOT / protocol)
    for name, digest in spec['frozen_sha256'].items():
        assert sha(name) == digest, name
    rules = capture.registry(); capture.previous.registry()
    public = ROOT / spec['report_directory']; public.mkdir(parents=True, exist_ok=False)
    try:
        stream = io.StringIO(); suite = unittest.TestSuite()
        for module in spec['test_modules']:
            suite.addTests(unittest.defaultTestLoader.loadTestsFromName(module))
        result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
        tests = dict(tests_run=result.testsRun, errors=len(result.errors), failures=len(result.failures),
            skipped=len(result.skipped), successful=result.wasSuccessful(), socket_and_dns_disabled=True,
            synthetic_policy_fixtures_are_not_live_status_proofs=True, log=stream.getvalue())
        write(public / 'tests.json', tests)
        assert result.wasSuccessful() and result.testsRun == spec['expected_tests']
        # The entire existing input is observed already. This is score/precision
        # parity, never another prospective cohort or economic sample.
        signal = read(spec['reference_signal']); registry = capture.frozen.load_registry()
        panel = pd.read_parquet(capture.frozen.checked(signal['common_input']['file'], signal['common_input']['sha256']))
        bundles = {n:joblib.load(capture.frozen.checked(p, registry['frozen_sha256'][p])) for n,p in registry['models'].items()}
        ranked = capture.frozen.score_four(panel, bundles, registry['original_features'], registry['candidate_features'])
        parity = {}
        for name, actual in ranked.items():
            saved = pd.read_csv(capture.frozen.checked(signal['rankings'][name]['file'], signal['rankings'][name]['sha256']))
            pd.testing.assert_frame_equal(actual, saved, check_exact=False, rtol=1e-14, atol=1e-14)
            assert actual.score.dtype == np.dtype('float64')
            parity[name] = dict(rows=len(actual), original_ranking_reproduced=True,
                score_array_sha256=hashlib.sha256(actual.score.to_numpy().tobytes()).hexdigest())
        old = read(signal['protocol']); rejections = []
        for name in spec['real_status_catalog_receipts']:
            receipt = read(name)
            try:
                policy.after_close(receipt['collected_at'], '2026-11-19')
            except ValueError as error:
                why = str(error)
            else:
                raise AssertionError('Morning directory was accepted as after-close evidence')
            assert policy.stamp(receipt['collected_at']) > policy.stamp(old['registered_at'])
            rejections.append(dict(receipt=name, actual_collected_at=receipt['collected_at'],
                current_day_afterclose_rejected=True, reason=why,
                unavailable_at_old_signal_registration=True, adopted_exclusion=False))
        parent = read(spec['inherited_state']); preserved = {}
        # v123 deliberately inherits the large historical inventory by reference.
        for state in [parent, read(parent['previous'])]:
            for group in ['artifact_sha256', 'source_binding_input_sha256', 'protected_code_sha256']:
                for name, digest in state.get(group, {}).items():
                    assert sha(name) == digest, name
                    assert name not in preserved or preserved[name] == digest, name
                    preserved[name] = digest
        assert sha('research/macos_sim_probe.swift') == parent['unrelated_swift_sha256']
        report = dict(status='PASS_V125_OFFLINE_SUSPENSION_ADAPTER_READINESS_ONLY',
            verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(protocol),
            adapter_registry=capture.REGISTRY, adapter_registry_sha256=sha(capture.REGISTRY),
            preserved_failure=spec['preserved_failure'], exchange_local_publication_dates=True,
            tests_run=result.testsRun, tests_errors=0, tests_failures=0,
            current_same_day_catalog_max_age_seconds=rules['catalog_max_age_seconds'],
            unchanged_reference_signal=spec['reference_signal'], model_score_parity=parity,
            original_input_is_observed_development_data=True,
            real_morning_catalog_rejections=rejections, inherited_files_rehashed=len(preserved),
            unrelated_swift_unchanged=True, full_original_denominator_preserved_by_synthetic_tests=True,
            no_actual_suspension_exclusions_adopted=True, new_http_requests=0, new_model_fits=0,
            new_account_replays=0, new_signals=0, new_mature_unseen_return_samples=0,
            qualified_win_rate=None, whole_history_net_metrics=None, model_promoted=False,
            independent_live_factor_backup_qualified=False,
            output_sha256={'tests.json':sha(str((public / 'tests.json').relative_to(ROOT)))})
        write(public / 'verification.json', report)
        print(json.dumps(report, ensure_ascii=False))
    except Exception as error:
        write(public / 'failure.json', dict(error_type=type(error).__name__, error=str(error), traceback=traceback.format_exc(),
            protocol_sha256=sha(protocol), new_http_requests=0, new_signals=0, qualified_win_rate=None))
        raise


if __name__ == '__main__':
    def offline(*args, **kwargs): raise AssertionError('Readiness verification is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        verify(sys.argv[1])
