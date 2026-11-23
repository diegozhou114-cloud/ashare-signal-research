"""Verify the distinct AKShare Tencent extended schema, including actual amount."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

import requests

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT/'research/asr_v53_extended_schema_probe.json'


def run():
    spec = json.loads(SPEC.read_text())
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(SPEC.relative_to(ROOT))], cwd=ROOT).decode().strip()
    for name in [str(SPEC.relative_to(ROOT)), str(Path(__file__).relative_to(ROOT))]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)
    directory = ROOT/'data_research/asr_v53/extended_schema_probe'
    directory.mkdir(parents=True, exist_ok=False)
    records = []
    for target in spec['requests']:
        row = dict(target, started_at=datetime.now(timezone.utc).isoformat())
        try:
            response = requests.get(target['url'], params=target['params'], timeout=(5, 15))
            path = directory/(target['name']+'.bin')
            with path.open('xb') as f: f.write(response.content)
            row.update(file=str(path.relative_to(ROOT)), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                       status=response.status_code, final_url=response.url, http_date=response.headers.get('Date'))
            response.raise_for_status()
            text = response.text
            data = json.loads(text[text.index('{'):])['data'][target['symbol']]
            values = data[target['key']]
            assert all(len(bar) >= 9 for bar in values)
            row.update(ok=True, rows=len(values), first_date=values[0][0], last_date=values[-1][0],
                       last_volume_hands=float(values[-1][5]), last_amount_cny=float(values[-1][8])*10000)
            raw_path = ROOT/'data_research/asr_v53/alternative_amount_probe'/(target['symbol'][:2]+'.'+target['symbol'][2:]+'.json')
            if target['key'] == 'day':
                reference = json.loads(raw_path.read_text())['rows'][-1]
                match = [bar for bar in values if bar[0] == reference[0]]
                assert len(match) == 1
                bar = match[0]
                row['previous_day_comparison'] = dict(date=reference[0],
                    volume_shares_equal=abs(float(bar[5])*100-float(reference[6])) <= 1,
                    amount_difference_cny=float(bar[8])*10000-float(reference[7]),
                    raw_close_equal=abs(float(bar[2])-float(reference[5])) < .011)
        except Exception as exc:
            row.update(ok=False, error=type(exc).__name__+': '+str(exc)[:400])
        row['finished_at'] = datetime.now(timezone.utc).isoformat()
        records.append(row)
        print(json.dumps(row, ensure_ascii=False), flush=True)
    result = dict(registration_commit=commit, records=records, attempted=len(records),
                  parsed=sum(r['ok'] for r in records), rankings_generated=False, qualified_win_rate=None)
    with (ROOT/'reports_v3/asr_v53/extended_schema_probe.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')


if __name__ == '__main__': run()
