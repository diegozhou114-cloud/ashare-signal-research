"""Audit exact dated provider status responses separately from executable prices."""
from collections import Counter
import csv
import gzip
import json
from pathlib import Path
import re
import subprocess

import asr_gap_sources_v60 as g

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v63_exact_raw_status.json'


def exact_status(payload, symbol, day):
    g.check(payload.get('source') == 'baostock_historical_status', 'Wrong status-source identity')
    g.check(payload.get('symbol') == symbol and payload.get('error_code') == '0', 'Status request failed or wrong security')
    fields = payload['fields']
    g.check(len(fields) == len(set(fields)) and {'date', 'code', 'tradestatus', 'isST'} <= set(fields), 'Invalid status schema')
    records = {}
    for values in payload['rows']:
        g.check(len(values) == len(fields), 'Malformed raw status row')
        row = dict(zip(fields, values))
        g.check(row['code'] == symbol[:2]+'.'+symbol[2:], 'Raw status code mismatch')
        g.check(row['date'] not in records, 'Duplicate raw status date')
        g.check(row['tradestatus'] in ('0', '1') and row['isST'] in ('0', '1'), 'Unknown provider status value')
        records[row['date']] = row
    row = records.get(day)
    if row is None:
        return dict(evidence_state='EXACT_PROVIDER_STATUS_ROW_ABSENT', tradestatus=None, isST=None)
    return dict(evidence_state='PROVIDER_REPORTED_NO_TRADE' if row['tradestatus'] == '0' else 'PROVIDER_REPORTED_TRADING_PRICE_STILL_MISSING',
                tradestatus=row['tradestatus'], isST=row['isST'])


def audit():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    g.check(commit, 'Raw-status protocol not committed')
    for path in (SPEC, 'asr_raw_status_v63.py', 'test_raw_status_v63.py'):
        g.check((ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT), 'Changed raw-status protocol')
    spec = json.loads((ROOT/SPEC).read_text())
    for path, digest in spec['input_sha256'].items():
        g.check(g.sha(ROOT/path) == digest, 'Frozen raw status changed')
    out = ROOT/spec['output']; out.mkdir(exist_ok=False)
    cache = json.loads((ROOT/spec['bars_manifest']).read_text())
    by_symbol = {r['symbol']: r for r in cache['results'] if r['ok']}
    tasks = sorted(set((r['symbol'], r['exact_benchmark_date']) for r in csv.DictReader((ROOT/spec['queue']).open())
                       if r['leg_status'].startswith('EXACT_BAR_MISSING_')))
    g.check(len(tasks) == spec['expected_dates'], 'Exact-date scope changed')
    results = []
    for symbol, day in tasks:
        record = dict(symbol=symbol, exact_date=day, evidence_kind='ARCHIVED_PROVIDER_ROW_ONLY',
                      primary_announcement_verified=False, price_available=False, new_fill=False)
        sources = [r for r in by_symbol[symbol]['receipts'] if r['file'].endswith('/status.json.gz')]
        try:
            g.check(len(sources) == 1, 'Missing/ambiguous archived status receipt')
            source = sources[0]; path = ROOT/spec['bars_root']/source['file']
            g.check(g.sha(path) == source['sha256'], 'Archived status payload changed')
            record.update(source_file=str(path.relative_to(ROOT)), source_sha256=source['sha256'])
            payload = json.loads(gzip.decompress(path.read_bytes()))
            record.update(exact_status(payload, symbol, day))
        except Exception as exc:
            record.update(evidence_state='RAW_STATUS_UNRESOLVED', tradestatus=None, isST=None,
                          error=type(exc).__name__+': '+str(exc)[:400])
        results.append(record)
    with (out/'exact_provider_status.json').open('x') as f:
        json.dump(results, f, ensure_ascii=False, indent=2); f.write('\n')
    summary = dict(phase='v63-exact-archived-provider-status', registration_commit=commit,
                   exact_dates=len(results), states=dict(Counter(r['evidence_state'] for r in results)),
                   explicit_provider_st_rows=sum(r['isST'] == '1' for r in results),
                   provider_claim_is_not_primary_or_pit_certification=True, original_price_targets_unchanged=True,
                   network_requests=0, new_quotes=0, new_fills=0, qualified_win_rate=None, whole_history_net_metrics=None)
    g.write_json(out/'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    audit()
