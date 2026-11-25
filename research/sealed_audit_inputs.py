"""Check archived audit inputs against the revision that sealed their report."""
from hashlib import sha256
import subprocess

from asr_signal_audit_v87 import ROOT, committed, path, sha


def check_sealed_inputs(report, frozen):
    committed(report)
    revision = None
    for file, digest in frozen.items():
        if sha(file) == digest:
            continue
        source = path(file).relative_to(ROOT)
        assert source.suffix == '.py', file
        if revision is None:
            report_path = path(report).relative_to(ROOT)
            revision = subprocess.check_output(
                ['git','log','-1','--format=%H','--',str(report_path)], cwd=ROOT,text=True).strip()
            assert revision
        original = subprocess.check_output(['git','show',f'{revision}:{source}'], cwd=ROOT)
        assert sha256(original).hexdigest() == digest, file
