"""One bounded Sina benchmark format probe; never a dated signal/context."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import requests

from asr_current_context_v80 import ContextHTTP
from asr_akshare_router_v79 import bounded_wait
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_forward_akshare_v80 import committed

ROOT = Path(__file__).resolve().parents[1]
PROTOCOL = 'research/asr_v88_benchmark_probe.json'


def worker(protocol):
    spec = json.loads((ROOT / protocol).read_text())
    directory = ROOT / spec['data_directory']
    result = dict(ok=False, diagnostic_only=True, started_at=datetime.now(timezone.utc).isoformat())
    try:
        with ContextHTTP(directory / 'http', 'finance.sina.com.cn', 1):
            requests.get(spec['url'], params=spec['params'])
        result['ok'] = True
    except Exception as exc:
        result.update(error_type=type(exc).__name__, error=str(exc)[:500])
    result['finished_at'] = datetime.now(timezone.utc).isoformat()
    write_json(directory / 'result.json', result)


def run():
    committed(ROOT / PROTOCOL)
    spec = json.loads((ROOT / PROTOCOL).read_text())
    for file, digest in spec['frozen_sha256'].items():
        if sha(ROOT / file) != digest: raise ValueError('Changed probe input: ' + file)
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False); public.mkdir(parents=True, exist_ok=False)
    with (directory / 'worker.log').open('x') as log:
        process = subprocess.Popen([sys.executable, '-m', 'research.probe_context_sina_v88', '--worker', PROTOCOL],
                                   cwd=ROOT, stdout=log, stderr=log)
        finished = bounded_wait(process, 15)
    if not finished:
        result = dict(ok=False, diagnostic_only=True, error_type='HARD_DEADLINE', child_reaped=True,
                      finished_at=datetime.now(timezone.utc).isoformat())
        write_json(directory / 'deadline.json', result)
    elif process.returncode != 0 or not (directory / 'result.json').exists():
        result = dict(ok=False, diagnostic_only=True, error_type='WORKER_EXIT', finished_at=datetime.now(timezone.utc).isoformat())
    else:
        result = json.loads((directory / 'result.json').read_text())
    files = {str(p.relative_to(ROOT)):sha(p) for p in directory.rglob('*') if p.is_file()}
    requests_count = len(list(directory.glob('http/*/request.json')))
    if requests_count > 1: raise ValueError('Probe request cap exceeded')
    output = dict(result, protocol=PROTOCOL, protocol_sha256=sha(ROOT / PROTOCOL),
                  registration_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                  new_http_requests=requests_count, evidence_sha256=files, real_context_accepted=False,
                  new_signal_days=0, new_performance_samples=0, new_training_runs=0, qualified_win_rate=None)
    write_json(public / 'probe.json', output)
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker': worker(sys.argv[2])
    else: run()
