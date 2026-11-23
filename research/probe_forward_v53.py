"""Bounded current-data probe; preserve raw responses and never produce rankings."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import requests

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT/'research/asr_v53_current_data_probe.json'
PUB = ROOT/'reports_v3/asr_v53'
DATA = ROOT/'data_research/asr_v53/probe'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    spec = json.loads(SPEC.read_text())
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(SPEC.relative_to(ROOT))], cwd=ROOT).decode().strip()
    assert SPEC.read_bytes() == subprocess.check_output(['git', 'show', commit+':'+str(SPEC.relative_to(ROOT))], cwd=ROOT)
    assert sha(Path(__file__)) == spec['collector_sha256']
    DATA.mkdir(parents=True, exist_ok=False)
    PUB.mkdir(parents=True, exist_ok=True)
    records = []
    for target in spec['requests']:
        row = dict(name=target['name'], started_at=datetime.now(timezone.utc).isoformat(), url=target['url'], params=target['params'])
        try:
            response = requests.get(target['url'], params=target['params'], timeout=(5, 15),
                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://gu.qq.com/'})
            path = DATA/(target['name']+'.bin')
            path.write_bytes(response.content)
            row.update(response_file=str(path.relative_to(ROOT)), sha256=sha(path),
                status=response.status_code, final_url=response.url, http_date=response.headers.get('Date'))
            response.raise_for_status()
            if target['name'] == 'quote_clock':
                import re
                bodies = re.findall(r'v_(\w+)="([^"]*)"', response.content.decode('gbk', errors='replace'))
                row['provider_clocks'] = {symbol: body.split('~')[30] for symbol, body in bodies if len(body.split('~')) > 30}
                assert set(row['provider_clocks']) == {'sh000300', 'sz000001'}
            elif target['name'] == 'eastmoney_raw':
                value = response.json()['data']
                assert value['code'] == '000001'
                rows = value['klines']
                row.update(rows=len(rows), first_date=rows[0].split(',')[0], last_date=rows[-1].split(',')[0])
            else:
                symbol = target['symbol']
                value = response.json()['data'][symbol]
                key = 'hfqday' if 'hfqday' in value else 'day'
                rows = value[key]
                row.update(rows=len(rows), first_date=rows[0][0], last_date=rows[-1][0], data_key=key)
            row['parsed'] = True
        except Exception as exc:
            row.update(parsed=False, error=type(exc).__name__+': '+str(exc)[:350])
        row['finished_at'] = datetime.now(timezone.utc).isoformat()
        records.append(row)
        print(target['name'], row.get('last_date', row.get('provider_clocks', row.get('error'))), flush=True)
    result = dict(phase='v53-fixed-current-source-probe-not-forward-validation',
        registration_commit=commit, spec_sha256=sha(SPEC), records=records,
        attempted=len(records), parsed=sum(r['parsed'] for r in records),
        rankings_generated=False, qualified_win_rate=None, new_market_replay=False)
    with (PUB/'current_data_probe.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')


if __name__ == '__main__':
    run()
