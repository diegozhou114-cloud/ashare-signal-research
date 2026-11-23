"""Independent row lookup and primary/provider comparison, without model returns."""
from collections import Counter
import csv
import gzip
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v63_exact_raw_status.json'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def audit():
    spec = read(SPEC)
    registration = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    for path in (SPEC, 'asr_raw_status_v63.py', 'test_raw_status_v63.py'):
        assert (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', registration+':'+path], cwd=ROOT), path
    for path, digest in spec['input_sha256'].items():
        assert sha(ROOT/path) == digest, path
    result_commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', 'reports_v3/asr_v63/exact_provider_status.json'], cwd=ROOT, text=True).strip()
    result_path = 'reports_v3/asr_v63/exact_provider_status.json'
    assert (ROOT/result_path).read_bytes() == subprocess.check_output(['git', 'show', result_commit+':'+result_path], cwd=ROOT)
    results = read(result_path)
    by_key = {(r['symbol'], r['exact_date']): r for r in results}
    with (ROOT/spec['queue']).open() as f:
        legs = list(csv.DictReader(f))
    keys = {(r['symbol'], r['exact_benchmark_date']) for r in legs if r['leg_status'].startswith('EXACT_BAR_MISSING_')}
    assert keys == set(by_key) and len(by_key) == len(results) == 327
    for key, row in by_key.items():
        payload = json.loads(gzip.decompress((ROOT/row['source_file']).read_bytes()))
        assert sha(ROOT/row['source_file']) == row['source_sha256']
        assert payload['symbol'] == key[0] and payload['source'] == 'baostock_historical_status' and payload['error_code'] == '0'
        positions = {name: i for i, name in enumerate(payload['fields'])}
        exact = [v for v in payload['rows'] if v[positions['date']] == key[1]]
        assert len(exact) <= 1
        if not exact:
            assert row['tradestatus'] is row['isST'] is None and row['evidence_state'] == 'EXACT_PROVIDER_STATUS_ROW_ABSENT'
        else:
            raw = exact[0]
            assert raw[positions['code']] == key[0][:2]+'.'+key[0][2:]
            assert raw[positions['tradestatus']] == row['tradestatus'] and raw[positions['isST']] == row['isST']
            assert row['evidence_state'] == ('PROVIDER_REPORTED_NO_TRADE' if row['tradestatus'] == '0' else 'PROVIDER_REPORTED_TRADING_PRICE_STILL_MISSING')
        assert row['price_available'] is False and row['new_fill'] is False and row['primary_announcement_verified'] is False
    with (ROOT/'reports_v3/asr_v61/updated_exact_date_inventory.csv').open() as f:
        primary = {(r['symbol'], r['exact_date']): r['current_evidence_state'] for r in csv.DictReader(f)}
    comparisons, conflicts = [], []
    for key, row in sorted(by_key.items()):
        p = primary[key]
        confirmed = p in ('PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE', 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE')
        conflict = confirmed and row['tradestatus'] == '1'
        if conflict: conflicts.append(key)
        comparisons.append(dict(symbol=key[0], exact_date=key[1], provider_status=row['evidence_state'],
                                 provider_is_st=row['isST'], primary_evidence_state=p,
                                 confirmed_primary_provider_conflict=conflict,
                                 primary_state_upgraded_by_provider=False, source_file=row['source_file'], source_sha256=row['source_sha256']))
    constraints = []
    for leg in legs:
        evidence = by_key.get((leg['symbol'], leg['exact_benchmark_date'])) if leg['leg_status'].startswith('EXACT_BAR_MISSING_') else None
        provider = evidence['evidence_state'] if evidence else 'ORIGINAL_LEG_STATE_RETAINED'
        action = 'EXACT_SOURCE_STATE_STILL_UNRESOLVED'
        if provider == 'PROVIDER_REPORTED_NO_TRADE':
            action = 'REJECT_ENTRY_NO_FILL' if leg['leg'] == 'entry' else 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'
        elif not evidence:
            action = 'ORIGINAL_LEG_STATE_RETAINED'
        constraints.append(dict(leg, provider_evidence_state=provider, provider_based_diagnostic_constraint=action,
                                fill_created=False, retrospective_selection_changed=False))
    out = ROOT/'reports_v3/asr_v63'
    for name, rows in [('primary_provider_comparison.csv', comparisons), ('provider_execution_constraints.csv', constraints)]:
        with (out/name).open('x', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n'); w.writeheader(); w.writerows(rows)
    receipt = dict(status='PASS', registration_commit=registration, result_commit=result_commit,
                   exact_date_rows_independently_checked=len(results), original_leg_rows_preserved=len(constraints),
                   explicit_provider_no_trade_dates=sum(r['tradestatus'] == '0' for r in results),
                   exact_provider_row_absent=[dict(symbol=r['symbol'], exact_date=r['exact_date']) for r in results if r['tradestatus'] is None],
                   primary_provider_conflicts=conflicts, provider_is_not_primary_or_full_pit=True,
                   constraint_counts=dict(Counter(r['provider_based_diagnostic_constraint'] for r in constraints)),
                   primary_evidence_state_counts=dict(Counter(r['primary_evidence_state'] for r in comparisons)),
                   new_quotes=0, new_fills=0, model_parameters_changed=False,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    with (out/'verification.json').open('x') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':audit()
