"""Run the unchanged historical test membership plus source financial boundaries."""
from datetime import datetime, timezone
import json
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
import time
import unittest
from unittest.mock import patch
import requests

from prepare_source_terms_v30 import ROOT, checked_spec, sha, write_new

PUB = ROOT/'reports_v3/asr_v30/batch01'


def run():
    checked_spec()
    if (PUB/'test_results.json').exists():
        raise ValueError('Do not overwrite passing regression evidence')
    modules = json.loads((ROOT/'reports_v3/asr_v29/test_results.json').read_text())['modules']+['test_source_terms_v30']
    assert len(modules) == len(set(modules))
    before = sha(ROOT/'models_v3/bundle.joblib'); started = time.monotonic()
    with patch.object(requests.sessions.Session, 'request', side_effect=AssertionError('Offline regression prohibits network')):
        result = unittest.TextTestRunner(verbosity=1).run(unittest.TestLoader().loadTestsFromNames(modules))
    after = sha(ROOT/'models_v3/bundle.joblib')
    value = dict(tested_at=datetime.now(timezone.utc).isoformat(), tests_run=result.testsRun,
                 failures=len(result.failures), errors=len(result.errors), passed=result.wasSuccessful(),
                 seconds=time.monotonic()-started, modules=modules, model_hash_before=before,
                 model_hash_after=after, model_unchanged=(before == after), network_requests=0,
                 external_review='NOT_USED_USER_REQUEST')
    passed = value['passed'] and value['model_unchanged']
    write_new(PUB/('test_results.json' if passed else 'test_failure_'+str(time.time_ns())+'.json'), value)
    print(value)
    return passed


if __name__ == '__main__':
    raise SystemExit(0 if run() else 1)
