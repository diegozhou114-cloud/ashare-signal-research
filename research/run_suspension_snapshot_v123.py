"""Run the registered source classifier and its boundary tests without networking."""
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

from asr_suspension_snapshot_v123 import classify_snapshot

ROOT = Path(__file__).resolve().parents[1]


def run(protocol):
    spec = json.loads((ROOT / protocol).read_text())
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for name, digest in spec['frozen_sha256'].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == digest, name
    outputs = [ROOT / spec[k] for k in ['classification_output', 'test_output']]
    assert not any(p.exists() for p in outputs), 'Outputs are append-only'
    probe = json.loads((ROOT / spec['snapshot_protocol']).read_text())
    payload = json.loads((ROOT / probe['data_directory'] / 'response.bin').read_text())
    classified = classify_snapshot(payload, probe['day'], spec['symbols'])
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromName('test_suspension_snapshot_v123'))
    tests = dict(tested_at=datetime.now(timezone.utc).isoformat(),
        tests_run=result.testsRun, errors=len(result.errors), failures=len(result.failures),
        skipped=len(result.skipped), successful=result.wasSuccessful(), log=stream.getvalue(),
        socket_and_dns_disabled=True, new_http_requests=0,
        preliminary_tests_already_run_before_registration=True,
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip())
    for path, value in zip(outputs, [classified, tests]):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('x') as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps({k:v for k,v in tests.items() if k != 'log'}, ensure_ascii=False))
    assert result.wasSuccessful() and result.testsRun == 7


if __name__ == '__main__':
    def offline(*args, **kwargs): raise AssertionError('Source classification is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
