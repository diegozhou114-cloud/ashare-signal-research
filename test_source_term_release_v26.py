"""Run frozen historical test membership plus v26 corruption tests without overwriting prior receipts."""
from datetime import datetime,timezone
import json
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
import time
import unittest
from unittest.mock import patch
import requests
from prepare_term_review_v26 import ROOT,PUB,checked_spec,sha


def run():
    checked_spec()
    target=PUB/'test_results.json'
    if target.exists():raise ValueError('Do not overwrite completed release receipt')
    modules=json.loads((ROOT/'reports_v3/asr_v25/test_results.json').read_text())['modules']+['test_source_term_review_v26']
    assert len(modules)==len(set(modules))
    before=sha(ROOT/'models_v3/bundle.joblib');start=time.monotonic()
    with patch.object(requests.sessions.Session,'request',side_effect=AssertionError('Offline regression prohibits network')):
        result=unittest.TextTestRunner(verbosity=1).run(unittest.TestLoader().loadTestsFromNames(modules))
    after=sha(ROOT/'models_v3/bundle.joblib')
    value=dict(tested_at=datetime.now(timezone.utc).isoformat(),tests_run=result.testsRun,failures=len(result.failures),errors=len(result.errors),
        passed=result.wasSuccessful(),seconds=time.monotonic()-start,model_hash_before=before,model_hash_after=after,
        model_unchanged=before==after,network_requests=0,modules=modules,external_review='NOT_USED_USER_REQUEST')
    output=target if result.wasSuccessful() and before==after else PUB/('test_failure_'+str(time.time_ns())+'.json')
    output.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');print(value)
    return value['passed'] and value['model_unchanged']


if __name__=='__main__':raise SystemExit(0 if run() else 1)
