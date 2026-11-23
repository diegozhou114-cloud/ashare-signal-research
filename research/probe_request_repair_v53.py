"""Diagnose request transport only; no features, scores or return calculations."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import requests

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT/'research/asr_v53_request_repair_probe.json'


def run():
    spec = json.loads(SPEC.read_text())
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(SPEC.relative_to(ROOT))], cwd=ROOT).decode().strip()
    for name in [str(SPEC.relative_to(ROOT)), str(Path(__file__).relative_to(ROOT))]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)
    directory = ROOT/'data_research/asr_v53/repair_probe'
    directory.mkdir(parents=True, exist_ok=False)
    records = []
    for target in spec['requests']:
        row = dict(target, started_at=datetime.now(timezone.utc).isoformat())
        try:
            response = requests.get(target['url'], params=target['params'], timeout=(5, 15),
                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://gu.qq.com/'})
            path = directory/(target['name']+'.bin')
            with path.open('xb') as f: f.write(response.content)
            row.update(file=str(path.relative_to(ROOT)), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                       status=response.status_code, final_url=response.url, http_date=response.headers.get('Date'))
            response.raise_for_status()
            data = response.json()['data']
            if 'eastmoney' in target['name']:
                values = data['klines']
                row.update(rows=len(values), first_date=values[0].split(',')[0], last_date=values[-1].split(',')[0], identity=data['code'])
            else:
                symbol = target['name'].split('_')[0]
                key = 'hfqday' if target['name'].endswith('_hfq') else 'day'
                values = data[symbol][key]
                row.update(rows=len(values), first_date=values[0][0], last_date=values[-1][0], data_key=key)
            row['ok'] = True
        except Exception as exc:
            row.update(ok=False, error=type(exc).__name__+': '+str(exc)[:500])
        row['finished_at'] = datetime.now(timezone.utc).isoformat()
        records.append(row)
        print(row['name'], row.get('rows'), row.get('last_date'), row.get('error'), flush=True)
    result = dict(registration_commit=commit, records=records, attempted=len(records),
                  parsed=sum(r['ok'] for r in records), rankings_generated=False, qualified_win_rate=None)
    with (ROOT/'reports_v3/asr_v53/request_repair_probe.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')


if __name__ == '__main__': run()
