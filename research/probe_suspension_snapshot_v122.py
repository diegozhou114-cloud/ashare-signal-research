"""One bounded call to AKShare's unchanged daily suspension-table upstream."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.collect_previous_session_documents_v100 import sha, write


def worker(protocol):
    import requests
    from requests.adapters import HTTPAdapter
    spec = json.loads((ROOT / protocol).read_text())
    data = ROOT / spec['data_directory']
    assert spec['url'] == 'https://datacenter-web.eastmoney.com/api/data/v1/get'
    session = requests.Session(); session.trust_env = False
    session.mount('https://', HTTPAdapter(max_retries=0))
    record = dict(url=spec['url'], params=spec['params'], started_at=datetime.now(timezone.utc).isoformat(),
                  retries=0, redirects_followed=0, ok=False)
    write(data / 'request.json', record)
    try:
        payload = bytearray()
        with session.get(spec['url'], params=spec['params'], timeout=(3, 5), allow_redirects=False, stream=True) as response:
            record['http_status'] = response.status_code
            response.raise_for_status()
            assert response.status_code == 200
            for chunk in response.iter_content(65536):
                payload.extend(chunk)
                if len(payload) > 2097152:
                    raise ValueError('Response exceeds 2MiB')
        file = data / 'response.bin'
        with file.open('xb') as out:
            out.write(payload)
        body = json.loads(payload)
        record.update(file=str(file.relative_to(ROOT)), sha256=sha(file), bytes=len(payload))
        assert body['success'] and body['result']['pages'] == 1
        rows = body['result']['data']
        assert len(rows) == body['result']['count']
        record.update(ok=True, rows=len(rows), raw_keys=sorted(rows[0]) if rows else [])
    except Exception as error:
        record.update(error_type=type(error).__name__, error=str(error))
    record['finished_at'] = datetime.now(timezone.utc).isoformat()
    write(data / 'receipt.json', record)


def collect(protocol):
    spec = json.loads((ROOT / protocol).read_text())
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for name, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / name) == digest, name
    data, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if data.exists() or public.exists():
        raise FileExistsError('Never overwrite an attempt')
    data.mkdir(parents=True); public.mkdir(parents=True)
    try:
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), 'worker', protocol],
            cwd=ROOT, capture_output=True, text=True, timeout=12)
        outcome = dict(returncode=result.returncode, stdout=result.stdout, stderr=result.stderr)
    except subprocess.TimeoutExpired:
        outcome = dict(error='HARD_TIMEOUT_CHILD_KILLED_AND_REAPED')
    receipt = json.loads((data / 'receipt.json').read_text()) if (data / 'receipt.json').exists() else None
    report = dict(protocol_sha256=sha(ROOT / protocol), registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], text=True).strip(),
        collected_at=datetime.now(timezone.utc).isoformat(), worker=outcome, receipt=receipt,
        maximum_http_requests=1, actual_http_requests=int((data / 'request.json').exists()),
        source='AKSHARE_UPSTREAM_SAME_REQUEST_NOT_SDK_DUPLICATE_PAGE_FETCH', classification=None, new_signals=0)
    write(public / 'collection.json', report)
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    worker(sys.argv[2]) if sys.argv[1] == 'worker' else collect(sys.argv[1])
