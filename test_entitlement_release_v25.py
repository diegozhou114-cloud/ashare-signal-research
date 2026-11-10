"""Historical offline suites plus terms/audit tests; only writes v25 receipts."""
import ast
from datetime import datetime,timezone
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
import time
import unittest
from unittest.mock import patch
import requests
from asr_reference_ingest import ROOT,dump,sha


def run():
    base=ast.parse((ROOT/'test_release_v31.py').read_text())
    modules=next(ast.literal_eval(n.value) for n in base.body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='modules' for t in n.targets))
    for name in ['test_blockers_release_v23.py','test_candidates_release_v24.py']:
        tree=ast.parse((ROOT/name).read_text())
        modules+=next(ast.literal_eval(n.value) for n in ast.walk(tree) if isinstance(n,ast.AugAssign)
            and isinstance(n.target,ast.Name) and n.target.id=='modules' and isinstance(n.value,(ast.List,ast.Tuple)))
    modules+=['test_entitlement_terms_v25','test_entitlement_audit_v25']
    before=sha(ROOT/'models_v3/bundle.joblib');start=time.monotonic()
    with patch.object(requests.sessions.Session,'request',side_effect=AssertionError('Offline regression prohibits network')):
        result=unittest.TextTestRunner(verbosity=1).run(unittest.TestLoader().loadTestsFromNames(modules))
    after=sha(ROOT/'models_v3/bundle.joblib')
    value=dict(tested_at=datetime.now(timezone.utc).isoformat(),tests_run=result.testsRun,failures=len(result.failures),errors=len(result.errors),
        passed=result.wasSuccessful(),seconds=time.monotonic()-start,model_hash_before=before,model_hash_after=after,
        model_unchanged=before==after,network_requests=0,modules=modules,external_review='NOT_USED_USER_REQUEST')
    pub=ROOT/'reports_v3/asr_v25'
    if not value['passed']:dump(pub/('test_failure_'+str(time.time_ns())+'.json'),value)
    dump(pub/'test_results.json',value);print(value);return value['passed'] and before==after


if __name__=='__main__':raise SystemExit(0 if run() else 1)
