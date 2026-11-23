"""Write-once, network-disabled verification of the new coverage-aware entry."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def verify(protocol):
    spec = json.loads((ROOT / protocol).read_text())
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    assert subprocess.check_output(['git', 'show', commit + ':' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    old = json.loads((ROOT / spec['previous_continuation']).read_text())
    counts = {}
    for key in ('artifact_sha256', 'source_binding_input_sha256', 'protected_code_sha256'):
        for path, digest in old[key].items():
            assert sha(path) == digest, path
        counts[key] = len(old[key])
    assert sha('research/macos_sim_probe.swift') == old['unrelated_swift_sha256']
    diff = subprocess.check_output(['git', 'diff', '--name-status', spec['additions_only_base']], cwd=ROOT, text=True)
    assert all(row.startswith('A\t') for row in diff.splitlines()), 'Non-additive tracked change'
    public = ROOT / spec['report_directory']
    public.mkdir(parents=True, exist_ok=False)
    live = json.loads((ROOT / spec['live_summary']).read_text())
    gaps = json.loads((ROOT / spec['gap_summary']).read_text())
    deadline = json.loads((ROOT / spec['deadline_evidence']).read_text())
    assert deadline['status'] == 'PASS_V89_OFFLINE_PROCESS_DEADLINE_AND_AKSHARE_FAILOVER'
    assert deadline['all_children_reaped'] and deadline['real_children_spawned'] == 8
    # Reuse sealed evidence; do not rerun its collector, account replay, or auditor.
    with patch.object(socket, 'socket', side_effect=AssertionError('Network prohibited')), \
         patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS prohibited')):
        from asr_market_data_v111 import DataRouter
        from test_market_data_v111 import CoverageRouterTests
        with (public / 'tests.txt').open('x') as log:
            suite = unittest.defaultTestLoader.loadTestsFromTestCase(CoverageRouterTests)
            tests = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
        assert tests.testsRun == spec['expected_test_methods']
        routes = []
        for case in gaps['cases']:
            router = DataRouter(public / 'routes' / case['symbol'], [case['required_session']], 1)
            results = [item['worker'] for item in case['attempts']]
            with patch('asr_market_data_v111.run_provider', side_effect=results) as worker:
                selected, receipt = router.fetch(case['symbol'], case['start'], case['end'])
            assert selected is None and worker.call_count == 2
            assert all(item['coverage']['missing_required_sessions'] == [case['required_session']] for item in receipt['attempts'])
            assert not router.unavailable
            routes.append(receipt)
    # Bind every consumed saved worker table, Sina factor response and comparison.
    sources = [spec['live_summary'], spec['gap_summary'], spec['deadline_evidence']]
    for case in gaps['cases']:
        sources += [item['worker']['bars'] for item in case['attempts']]
    for item in live['results']:
        sources += [item['result']['bars']]
        for attempt in item['route']['attempts']:
            if attempt.get('ok'):
                sources.append(attempt['bars'])
    backup = Path(live['results'][2]['route']['attempts'][1]['bars']).parent
    sources += [str(p) for p in backup.glob('http/*/request.json')]
    sources += [str(p) for p in backup.glob('http/*/response.bin')]
    source_sha = {str((ROOT / p).relative_to(ROOT)):sha(p) for p in sources}
    # Confirm all bound old/new files still match after the diagnostic.
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    report = dict(status='PASS_V111_SESSION_COVERAGE_FAILOVER' if tests.wasSuccessful() else 'FAIL_V111_TESTS',
                  finished_at=datetime.now(timezone.utc).isoformat(), registration_commit=commit,
                  protocol_sha256=sha(protocol), tests_run=tests.testsRun,
                  test_failures=len(tests.failures), test_errors=len(tests.errors),
                  original_manifest_hash_counts=counts, historical_cases=len(routes),
                  historical_provider_decisions=sum(len(r['attempts']) for r in routes),
                  historical_missing_dates_resolved=0, new_external_http_requests=0,
                  timeout_tests='INJECTED_WORKER_RESULTS_NOT_NEW_PROCESS_OR_LIVE_OUTAGE_TESTS',
                  real_child_deadline_evidence=spec['deadline_evidence'],
                  previous_real_children_reaped=deadline['all_children_reaped'],
                  frozen_capture_entry_unchanged=True, independent_factor_backup_qualified=False,
                  new_signals=0, new_model_fits=0, new_account_replays=0,
                  new_mature_unseen_return_samples=0, qualified_win_rate=None, model_promoted=False,
                  sources_sha256=source_sha, frozen_sha256=spec['frozen_sha256'],
                  output_sha256={str(p.relative_to(ROOT)):sha(p) for p in public.rglob('*') if p.is_file()})
    with (public / 'verification.json').open('x') as output:
        json.dump(report, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write('\n')
    print(json.dumps({k:v for k,v in report.items() if not k.endswith('sha256')}, ensure_ascii=False))
    if not tests.wasSuccessful():
        raise SystemExit(2)


if __name__ == '__main__':
    verify(sys.argv[1])
