"""Verify Tencent date coverage for the same three historical gaps tested in v110."""
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_market_data_v145 import TENCENT, run_provider, sha, write_json


def run(protocol):
    path = ROOT / protocol
    raw = path.read_bytes()
    if subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT) != raw:
        raise ValueError('Unregistered historical sources')
    spec = json.loads(raw)
    for source, digest in spec['frozen_sha256'].items():
        if sha(ROOT/source) != digest:
            raise ValueError('Changed historical probe input')
    directory = ROOT/spec['data_directory']
    output = ROOT/spec['report_directory']
    directory.mkdir(parents=True,exist_ok=False)
    output.mkdir(parents=True,exist_ok=False)
    records = []
    for target in spec['cases']:
        symbol = target['symbol']
        result = run_provider(directory/symbol,TENCENT,symbol,target['start'],target['end'])
        record = dict(target,worker=result,required_session_present=False)
        if result['ok']:
            path = Path(result['bars'])
            if sha(path) != result['bars_sha256']:
                raise ValueError('Changed historical bar table')
            table = pd.read_parquet(path)
            record['required_session_present'] = bool(table.date.eq(target['required_session']).any())
            record['rows'] = len(table)
        records.append(record)
        if result.get('category') == 'UNAVAILABLE':
            break
    calls = len(list(directory.rglob('http/*/request.json')))
    assert calls <= spec['maximum_http_requests']
    evidence = {str(p.relative_to(ROOT)):sha(p) for p in directory.rglob('*') if p.is_file()}
    report = dict(protocol_sha256=sha(ROOT/protocol),records=records,actual_http_requests=calls,
        new_date_candidates=sum(r['required_session_present'] for r in records),raw_quote_candidates_only=True,
        certified_trade_or_pit=False,qualified_win_rate=None,evidence_sha256=evidence)
    write_json(output/'summary.json',report)
    print({k:v for k,v in report.items() if k not in ('evidence_sha256','records')})


if __name__=='__main__':
    run(sys.argv[1])
