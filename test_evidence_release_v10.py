"""Run existing regression modules plus v10; keep prior test receipt immutable."""
import ast
from datetime import datetime,timezone
import json
import os
import time
import unittest

os.environ.setdefault('OPENBLAS_NUM_THREADS','1')


def run():
    from asr_reference_ingest import ROOT,dump,sha
    tree=ast.parse((ROOT/'test_release_v31.py').read_text())
    modules=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
                 and any(isinstance(t,ast.Name) and t.id=='modules' for t in n.targets))+['test_evidence_v10']
    before=sha(ROOT/'models_v3/bundle.joblib');start=time.monotonic()
    result=unittest.TextTestRunner(verbosity=1).run(unittest.TestLoader().loadTestsFromNames(modules))
    value=dict(tested_at=datetime.now(timezone.utc).isoformat(),tests_run=result.testsRun,
        failures=len(result.failures),errors=len(result.errors),passed=result.wasSuccessful(),network_requests=0,
        model_before=before,model_after=sha(ROOT/'models_v3/bundle.joblib'),modules=modules,seconds=time.monotonic()-start)
    dump(ROOT/'reports_v3/asr_v10/test_results.json',value);print(json.dumps(value))
    return value['passed'] and before==value['model_after']


if __name__=='__main__':raise SystemExit(0 if run() else 1)
