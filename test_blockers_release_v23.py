"""Frozen offline regressions and non-executable blocker diagnostics."""
import ast
from datetime import datetime, timezone
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
import time
import unittest

from asr_reference_ingest import ROOT, dump, sha


def run():
    tree = ast.parse((ROOT/'test_release_v31.py').read_text())
    modules = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id == 'modules' for t in n.targets))
    modules += ['test_evidence_v10','test_validation_v11','test_evidence_v12','test_actions_v13','test_cash_v14',
        'test_legacy_v15','test_targeted_v16','test_share_expansion_v17','test_coverage_v18','test_primary_v19',
        'test_holding_tax_v20','test_terms_v21','test_suspension_v22','test_blockers_v23']
    before = sha(ROOT/'models_v3/bundle.joblib');start = time.monotonic()
    result = unittest.TextTestRunner(verbosity=1).run(unittest.TestLoader().loadTestsFromNames(modules))
    after = sha(ROOT/'models_v3/bundle.joblib')
    value = dict(tested_at=datetime.now(timezone.utc).isoformat(),tests_run=result.testsRun,failures=len(result.failures),errors=len(result.errors),
        passed=result.wasSuccessful(),seconds=time.monotonic()-start,model_hash_before=before,model_hash_after=after,
        model_unchanged=before == after,network_requests=0,modules=modules,external_review='NOT_USED_USER_REQUEST')
    directory = ROOT/'reports_v3/asr_v23';directory.mkdir(exist_ok=True)
    if not value['passed']: dump(directory/('test_failure_'+str(time.time_ns())+'.json'),value)
    dump(directory/'test_results.json',value);print(value)
    return result.wasSuccessful() and before == after


if __name__ == '__main__': raise SystemExit(0 if run() else 1)
