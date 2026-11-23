"""Inventory local exact-date reference fields; never derive limits or executions."""
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import csv
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent
ALIASES = {
    'preclose': ['preclose', 'pre_close', 'raw_preclose', 'prev_close', 'previous_close'],
    'limit_up': ['limit_up', 'up_limit'],
    'limit_down': ['limit_down', 'down_limit'],
    'limit_reference': ['limit_reference', 'reference_price'],
}
VALUE_FIELDS = {n for names in ALIASES.values() for n in names}


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read_csv(path):
    with (ROOT / path).open(newline='') as handle:
        return list(csv.DictReader(handle))


def write_json(path, value):
    with (ROOT / path).open('x') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')


def write_csv(path, rows, fields):
    with (ROOT / path).open('x', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def day(value):
    if isinstance(value, datetime):
        if value.time().isoformat() != '00:00:00':
            raise ValueError('Intraday timestamp in daily archive')
        value = value.date().isoformat()
    if isinstance(value, date):
        value = value.isoformat()
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError('Noncanonical archive date')
    return value


def targets(rows):
    result = []
    for index, row in enumerate(rows):
        if row['exit_scope'] != 'AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY':
            continue
        formal = row['opening_observation_method'] != 'NO_FORMAL_RESUMPTION_NOT_PROBED'
        observed = row['opening_observation_date'] if formal else row['first_provider_trade_date']
        if not (day(row['signal_date']) <= day(row['exact_benchmark_date']) <= day(observed)):
            raise ValueError('Invalid diagnostic observation window')
        result.append(dict(original_row_index=index, symbol=row['symbol'], signal_date=row['signal_date'],
            selected_by=row['selected_by'], original_target_date=row['exact_benchmark_date'], quote_date=observed,
            quote_origin='FORMAL_BOUNDARY' if formal else 'PROVIDER_ONLY',
            quote_provider_is_st=row['provider_is_st'] if formal else row['followup_provider_is_st']))
    return result


def numeric_observation(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return dict(state='EMPTY', value=None)
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return dict(state='INVALID', value=str(value))
    return dict(state='POSITIVE_OBSERVATION' if number.is_finite() and number > 0 else 'INVALID',
                value=str(value))


def load_table(path, symbol):
    """Read registered table containers only; unsupported shapes stay explicit."""
    path = ROOT / path
    label = ''
    if path.suffix == '.parquet':
        names = pq.ParquetFile(path).schema_arrow.names
        keep = [n for n in names if n in VALUE_FIELDS | {'date', 'day', 'symbol', 'code'}]
        rows = pq.read_table(path, columns=keep).to_pylist()
    elif path.suffix == '.csv':
        with path.open(newline='') as handle:
            reader = csv.DictReader(handle)
            names, rows = reader.fieldnames, list(reader)
    else:
        payload = json.loads(gzip.decompress(path.read_bytes()) if path.suffix == '.gz' else path.read_bytes())
        if isinstance(payload, dict):
            if payload.get('symbol', symbol) != symbol:
                raise ValueError('Wrong archive symbol')
            if 'error_code' in payload and str(payload['error_code']) != '0':
                return list(payload), [], 'FAILED_PROVIDER_RESPONSE', str(payload.get('source', ''))
            label = str(payload.get('source', ''))
            if 'fields' in payload and 'rows' in payload:
                names = payload['fields']
                if any(len(v) != len(names) for v in payload['rows']):
                    raise ValueError('Malformed raw row')
                rows = [dict(zip(names, v)) for v in payload['rows']]
            elif isinstance(payload.get('normalized_raw'), list):
                rows = payload['normalized_raw']
                names = sorted(set().union(*(r.keys() for r in rows))) if rows else []
            else:
                return list(payload), [], 'UNSUPPORTED_CONTAINER', label
        elif isinstance(payload, list) and all(isinstance(r, dict) for r in payload):
            rows = payload
            names = sorted(set().union(*(r.keys() for r in rows))) if rows else []
        else:
            return [], [], 'UNSUPPORTED_CONTAINER', label
    if not names or len(names) != len(set(names)):
        raise ValueError('Empty or duplicate archive fields')
    if not {'date', 'day'} & set(names):
        return names, [], 'NO_DATE_COLUMN', label
    seen = set()
    for row in rows:
        for field in ('symbol', 'code'):
            if field in row and str(row[field]).replace('.', '') != symbol:
                raise ValueError('Wrong row security')
        current = day(row['date'] if 'date' in row else row['day'])
        if current in seen:
            raise ValueError('Duplicate archive date')
        seen.add(current)
    return names, rows, 'TABLE_AVAILABLE', label


def probe(names, row):
    return {kind: {n: numeric_observation(row.get(n)) for n in fields if n in names}
            for kind, fields in ALIASES.items()}


def overlaps(event, start, end):
    return [field for field in ('record_date', 'ex_date')
            if event[field] and start <= day(event[field]) <= end]


def run(spec_path):
    spec = json.loads((ROOT / spec_path).read_text())
    registration = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', spec_path], cwd=ROOT, text=True).strip()
    if not registration:
        raise ValueError('Unsealed protocol')
    for path, digest in {**spec['input_sha256'], **spec['implementation_sha256']}.items():
        if sha(path) != digest:
            raise ValueError('Changed frozen input: ' + path)
    receipt = json.loads((ROOT / spec['test_receipt']).read_text())
    if receipt['status'] != 'PASS' or receipt['spec_sha256'] != sha(spec_path):
        raise ValueError('Missing protocol-matched tests')
    legs = targets(read_csv(spec['previous_rows']))
    pairs = sorted({(r['symbol'], r['quote_date']) for r in legs})
    if len(legs) != spec['expected_legs'] or len(pairs) != spec['expected_pairs']:
        raise ValueError('Changed diagnostic denominator')
    dates_by_symbol = defaultdict(set)
    for symbol, observed in pairs:
        dates_by_symbol[symbol].add(observed)
    schemas, observations = [], []
    for source in spec['sources']:
        path, symbol = source['file'], source['symbol']
        names, rows, state, label = load_table(path, symbol)
        lookup = {day(r['date'] if 'date' in r else r['day']): (i, r) for i, r in enumerate(rows)}
        schemas.append(dict(source_file=path, source_sha256=source['sha256'], symbol=symbol,
            archive_family=source['family'], table_state=state, source_label=label,
            fields_json=json.dumps(names), rows=len(rows)))
        for observed in sorted(dates_by_symbol[symbol]):
            match = lookup.get(observed)
            row_index, row = match if match else ('', {})
            observations.append(dict(symbol=symbol, quote_date=observed, source_file=path,
                source_sha256=source['sha256'], source_row_index=row_index,
                observation_state=state if state != 'TABLE_AVAILABLE' else
                    'EXACT_DATE_OBSERVED' if match else 'EXACT_DATE_ABSENT',
                fields_json=json.dumps(probe(names, row), ensure_ascii=False) if match else '{}',
                qualified_limit_reference=False, fill_verified=False))
    events = read_csv(spec['event_catalog'])
    intervals = read_csv(spec['identity_intervals'])
    event_matches = []
    for leg in legs:
        matching = [(i, e, overlaps(e, leg['signal_date'], leg['quote_date']))
                    for i, e in enumerate(events) if e['symbol'] == leg['symbol']]
        matching = [(i, e, fields) for i, e, fields in matching if fields]
        for i, event, fields in matching:
            event_matches.append(dict(original_row_index=leg['original_row_index'], symbol=leg['symbol'],
                catalog_row_index=i, record_date=event['record_date'], ex_date=event['ex_date'],
                overlapping_date_fields='|'.join(fields),
                primary_event_verified=event['primary_event_verified'],
                identity_primary_verified_v13=event['identity_primary_verified_v13'],
                action_type_v13=event['action_type_v13'], record_date_conflict=event['record_date_conflict'],
                actual_entitlement_verified=False))
        identity_rows = [r for r in intervals if r['symbol'] == leg['symbol']]
        leg.update(candidate_events_in_calendar_window=len(matching),
            identity_catalog_rows=len(identity_rows), identity_continuity_verified=False,
            complete_period_rights_verified=False, original_entry_fill_verified=False,
            actual_exit_fill_verified=False, account_replay_eligible=False)
    out = ROOT / spec['output']
    out.mkdir(parents=True, exist_ok=False)
    event_fields = ['original_row_index', 'symbol', 'catalog_row_index', 'record_date', 'ex_date',
                    'overlapping_date_fields', 'primary_event_verified', 'identity_primary_verified_v13',
                    'action_type_v13', 'record_date_conflict', 'actual_entitlement_verified']
    for name, values, fields in [('source_schemas.csv', schemas, list(schemas[0])),
            ('exact_reference_observations.csv', observations, list(observations[0])),
            ('diagnostic_legs.csv', legs, list(legs[0])), ('candidate_event_overlaps.csv', event_matches, event_fields)]:
        write_csv(out / name, values, fields)
    positive_pairs = {kind: set() for kind in ALIASES}
    for row in observations:
        for kind, fields in json.loads(row['fields_json']).items():
            if any(v['state'] == 'POSITIVE_OBSERVATION' for v in fields.values()):
                positive_pairs[kind].add((row['symbol'], row['quote_date']))
    summary = dict(status='PAPER_ONLY_BLOCKED', registration_commit=registration,
        diagnostic_legs=len(legs), unique_security_dates=len(pairs), target_symbols=len(dates_by_symbol),
        archive_files=len(schemas), archive_family_counts=dict(Counter(r['archive_family'] for r in schemas)),
        source_table_states=dict(Counter(r['table_state'] for r in schemas)),
        exact_date_source_checks=len(observations), observation_states=dict(Counter(r['observation_state'] for r in observations)),
        unique_pairs_with_positive_field={k:len(v) for k, v in positive_pairs.items()},
        candidate_event_catalog_rows=len(events), candidate_event_leg_overlaps=len(event_matches),
        legs_with_candidate_event_overlap=sum(r['candidate_events_in_calendar_window'] > 0 for r in legs),
        unique_overlapping_catalog_events=len({r['catalog_row_index'] for r in event_matches}),
        absence_of_catalog_matches_proves_no_rights=False, qualified_limit_references=0,
        historical_identity_continuity_certified=0, complete_period_rights_certified=0,
        new_http_requests=0, new_market_requests=0, new_fills=0, new_account_replays=0,
        source_requests_used=1717, source_request_cap=1717,
        qualified_win_rate=None, whole_history_net_metrics=None,
        output_sha256={p.name:sha(p) for p in sorted(out.iterdir())})
    write_json(out / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run(sys.argv[1])
