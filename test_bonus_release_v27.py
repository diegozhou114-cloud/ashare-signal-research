"""File-based regression entry point, required by macOS multiprocessing spawn."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch

os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
import requests

ROOT = Path(__file__).resolve().parent
PUB = ROOT / 'reports_v3/asr_v27'


def run():
    old = json.loads((ROOT / 'reports_v3/asr_v26/stage2/test_results.json').read_text())
    modules = old['modules'] + ['test_bonus_tax_v27']
    assert len(modules) == len(set(modules))
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    before = sha(ROOT / 'models_v3/bundle.joblib')
    start = time.monotonic()
    with patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('Offline regressions prohibit network')):
        result = unittest.TextTestRunner(verbosity=1).run(unittest.TestLoader().loadTestsFromNames(modules))
    after = sha(ROOT / 'models_v3/bundle.joblib')
    value = dict(tested_at=datetime.now(timezone.utc).isoformat(), modules=modules,
        tests_run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
        passed=result.wasSuccessful(), seconds=time.monotonic() - start,
        prior_tests=old['tests_run'], new_tests=result.testsRun - old['tests_run'], network_requests=0,
        model_hash_before=before, model_hash_after=after, model_unchanged=before == after,
        runner_file_sha256=sha(Path(__file__)))
    passed = result.wasSuccessful() and before == after
    output = PUB / ('test_results.json' if passed else 'test_failure_' + str(time.time_ns()) + '.json')
    with output.open('x') as handle:
        handle.write(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    print(value)
    return passed


if __name__ == '__main__':
    raise SystemExit(0 if run() else 1)
