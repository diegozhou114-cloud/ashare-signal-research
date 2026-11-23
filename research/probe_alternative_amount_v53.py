"""Two serialized Baostock transport/actual-amount probes; preserve original fields."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import time

import baostock as bs

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT/'research/asr_v53_alternative_amount_probe.json'


def run():
    spec = json.loads(SPEC.read_text())
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(SPEC.relative_to(ROOT))], cwd=ROOT).decode().strip()
    for name in [str(SPEC.relative_to(ROOT)), str(Path(__file__).relative_to(ROOT))]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT)
    directory = ROOT/'data_research/asr_v53/alternative_amount_probe'
    directory.mkdir(parents=True, exist_ok=False)
    socket.setdefaulttimeout(spec['timeout_seconds'])
    records = []
    login = bs.login()
    result = dict(registration_commit=commit, login_code=login.error_code, login_message=login.error_msg,
                  attempted=0, parsed=0, records=records, rankings_generated=False, qualified_win_rate=None)
    try:
        if login.error_code != '0': raise ValueError('Login failed')
        for symbol in spec['symbols']:
            start = time.monotonic()
            row = dict(symbol=symbol, started_at=datetime.now(timezone.utc).isoformat())
            try:
                q = bs.query_history_k_data_plus(symbol, spec['fields'], start_date=spec['start_date'],
                    end_date=spec['end_date'], frequency=spec['frequency'], adjustflag=spec['adjustflag'])
                rows = []
                while q.next(): rows.append(q.get_row_data())
                raw = dict(fields=q.fields, rows=rows, error_code=q.error_code, error_message=q.error_msg)
                path = directory/(symbol+'.json')
                with path.open('x') as f: json.dump(raw, f, ensure_ascii=False, indent=2); f.write('\n')
                row.update(file=str(path.relative_to(ROOT)), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                           rows=len(rows), fields=q.fields, error_code=q.error_code)
                if q.error_code != '0' or not rows: raise ValueError('Error or empty rows')
                row.update(ok=True, first_date=rows[0][0], last_date=rows[-1][0])
            except Exception as exc:
                row.update(ok=False, error=type(exc).__name__+': '+str(exc)[:400])
            row.update(finished_at=datetime.now(timezone.utc).isoformat(), seconds=time.monotonic()-start)
            records.append(row)
            print(symbol, row.get('rows'), row.get('last_date'), row['seconds'], row.get('error'), flush=True)
    except Exception as exc:
        result['error'] = type(exc).__name__+': '+str(exc)[:400]
    finally:
        bs.logout()
        result.update(attempted=len(records), parsed=sum(r['ok'] for r in records))
        with (ROOT/'reports_v3/asr_v53/alternative_amount_probe.json').open('x') as f:
            json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')


if __name__ == '__main__': run()
