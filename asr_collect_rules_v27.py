"""Serial, budgeted public-source collection for the registered v27 questions."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
SPEC = ROOT / 'research/asr_v27_common_rules.json'
DATA = ROOT / 'data_research/asr_v27/http'
MANIFEST = ROOT / 'reports_v3/asr_v27/requests.json'


def fetch(url, *, params=None, data=None):
    spec = json.loads(SPEC.read_text())
    rows = json.loads(MANIFEST.read_text()) if MANIFEST.exists() else []
    method = 'POST' if data is not None else 'GET'
    identity = dict(method=method, url=url, params=params, data=data)
    DATA.mkdir(parents=True, exist_ok=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    # Redirects are explicit requests and count against the same fixed budget.
    for _ in range(5):
        cached = next((r for r in rows if r['request'] == identity), None)
        if cached is not None:
            if cached.get('file') and hashlib.sha256((ROOT / cached['file']).read_bytes()).hexdigest() != cached['sha256']:
                raise ValueError('Changed cached response')
            if 'redirect_to' not in cached:
                return cached
            url = cached['redirect_to']
            method, params, data = 'GET', None, None
            identity = dict(method=method, url=url, params=params, data=data)
            continue
        if len(rows) >= spec['network']['max_requests']:
            raise ValueError('Registered network budget exhausted')
        row = dict(index=len(rows), request=identity,
                   started_at=datetime.now(timezone.utc).isoformat())
        rows.append(row)
        MANIFEST.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + '\n')
        try:
            response = requests.request(method, url, params=params, data=data,
                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.cninfo.com.cn/'},
                timeout=tuple(spec['network']['timeout_seconds']), allow_redirects=False)
            digest = hashlib.sha256(response.content).hexdigest()
            suffix = '.pdf' if response.content.startswith(b'%PDF') else '.html'
            path = DATA / (str(row['index']).zfill(3) + '__' + digest[:12] + suffix)
            path.write_bytes(response.content)
            row.update(status=response.status_code, response_url=response.url,
                       file=str(path.relative_to(ROOT)), sha256=digest,
                       content_type=response.headers.get('Content-Type'), bytes=len(response.content))
            if response.is_redirect:
                from urllib.parse import urljoin
                row['redirect_to'] = urljoin(response.url, response.headers['Location'])
        except requests.RequestException as exc:
            row['error'] = str(exc)
        row['finished_at'] = datetime.now(timezone.utc).isoformat()
        MANIFEST.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + '\n')
        if 'redirect_to' not in row:
            return row
        url = row['redirect_to']
        method, params, data = 'GET', None, None
        identity = dict(method=method, url=url, params=params, data=data)
    raise ValueError('Redirect limit reached; all responses retained')


if __name__ == '__main__':
    import sys
    print(json.dumps(fetch(sys.argv[1]), ensure_ascii=False, indent=2))
