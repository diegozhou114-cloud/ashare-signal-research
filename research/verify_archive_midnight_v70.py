"""Independent local-container/date/field verification, without importing publisher."""
from collections import Counter, defaultdict
from datetime import datetime, date, timezone
from decimal import Decimal, InvalidOperation
import csv
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def csv_read(path):
    with (ROOT / path).open(newline='') as handle:
        return list(csv.DictReader(handle))


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sealed(path):
    commit = subprocess.check_output(['git','log','-1','--format=%H','--',str(path)], cwd=ROOT, text=True).strip()
    check(bool(commit), 'Uncommitted artifact: '+str(path))
    blob = subprocess.check_output(['git','show',commit+':'+str(path)], cwd=ROOT)
    check(hashlib.sha256(blob).hexdigest() == digest(path), 'Unsealed artifact: '+str(path))
    return commit


def independent_day(value):
    if len(value) == 10:
        check(date.fromisoformat(value).isoformat() == value, 'Invalid daily date')
        return value
    check(len(value) >= 19 and value[10] in ('T',' '), 'Unsupported date serialization')
    stamp = datetime.fromisoformat(value)
    check(stamp.tzinfo is None and stamp.hour == stamp.minute == stamp.second == stamp.microsecond == 0,
          'Non-midnight or zoned date')
    return stamp.date().isoformat()


def run(spec_path):
    spec = json.loads((ROOT / spec_path).read_text()); registration = sealed(spec_path)
    for path, expected in {**spec['input_sha256'], **spec['implementation_sha256']}.items():
        check(digest(path) == expected, 'Frozen fingerprint changed: '+path)
    out = Path(spec['output'])
    summary = json.loads((ROOT / out / 'summary.json').read_text())
    publication = sealed(out / 'summary.json')
    for name, expected in summary['output_sha256'].items():
        check(sealed(out / name) == publication and digest(out / name) == expected, 'Unsealed publication')
    tests = json.loads((ROOT / spec['test_receipt']).read_text()); sealed(spec['test_receipt'])
    prior = json.loads((ROOT / spec['original_test_receipt']).read_text()); sealed(spec['original_test_receipt'])
    check(prior['status'] == 'PASS' and prior['tests_run'] == 10 and prior['exit_code'] == 0, 'Prior tests not passing')
    check(tests['status'] == 'PASS' and tests['exit_code'] == 0 and tests['tests_run'] == 4 and
          tests['spec_sha256'] == digest(spec_path) and tests['implementation_sha256'] == spec['implementation_sha256'],
          'Missing successful tests')
    schemas = csv_read(out / 'source_schemas.csv')
    observations = csv_read(out / 'exact_reference_observations.csv')
    actual_legs = csv_read(out / 'diagnostic_legs.csv')
    events_actual = csv_read(out / 'candidate_event_overlaps.csv')
    old = csv_read(spec['previous_rows']); expected_legs = []
    for i, row in enumerate(old):
        if row['exit_scope'] == 'AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY':
            formal = row['opening_observation_method'] != 'NO_FORMAL_RESUMPTION_NOT_PROBED'
            observed = row['opening_observation_date'] if formal else row['first_provider_trade_date']
            expected_legs.append(dict(original_row_index=str(i), symbol=row['symbol'], signal_date=row['signal_date'],
                selected_by=row['selected_by'], original_target_date=row['exact_benchmark_date'], quote_date=observed,
                quote_origin='FORMAL_BOUNDARY' if formal else 'PROVIDER_ONLY',
                quote_provider_is_st=row['provider_is_st'] if formal else row['followup_provider_is_st']))
    pairs = {(r['symbol'],r['quote_date']) for r in expected_legs}
    check(len(old) == 860 and len(expected_legs) == 232 and len(pairs) == 225, 'Changed denominator')
    check(len(schemas) == len(spec['sources']), 'Source dropped')
    expected_observations, field_positive = [], defaultdict(set)
    for source, schema in zip(spec['sources'], schemas):
        path = ROOT / source['file']; symbol = source['symbol']; rows = []; label = ''; state = 'TABLE_AVAILABLE'
        if path.suffix == '.parquet':
            table = pq.ParquetFile(path); names = table.schema_arrow.names
            columns = set(sum(spec['aliases'].values(), [])) | {'date','day','symbol','code'}
            rows = table.read(columns=[n for n in names if n in columns]).to_pylist()
        elif path.suffix == '.csv':
            with path.open() as handle:
                reader = csv.DictReader(handle); names = reader.fieldnames; rows = list(reader)
        else:
            with (gzip.open(path,'rt') if path.suffix == '.gz' else path.open()) as handle:
                payload = json.load(handle)
            if isinstance(payload, dict):
                check(payload.get('symbol', symbol) == symbol, 'Wrong source identity')
                label = str(payload.get('source',''))
                if 'error_code' in payload and str(payload['error_code']) != '0':
                    state, names = 'FAILED_PROVIDER_RESPONSE', list(payload)
                elif 'rows' in payload and 'fields' in payload:
                    names = payload['fields']; check(all(len(v) == len(names) for v in payload['rows']), 'Malformed source')
                    rows = [dict(zip(names,v)) for v in payload['rows']]
                elif isinstance(payload.get('normalized_raw'),list):
                    rows = payload['normalized_raw']; names = sorted({n for r in rows for n in r})
                else:
                    state, names = 'UNSUPPORTED_CONTAINER', list(payload)
            elif isinstance(payload,list) and all(isinstance(v,dict) for v in payload):
                rows = payload; names = sorted({n for r in rows for n in r})
            else:
                state, names = 'UNSUPPORTED_CONTAINER', []
        if state == 'TABLE_AVAILABLE' and not {'date','day'} & set(names):
            state, rows = 'NO_DATE_COLUMN', []
        check(schema == dict(source_file=source['file'], source_sha256=source['sha256'], symbol=symbol,
            archive_family=source['family'], table_state=state, source_label=label,
            fields_json=json.dumps(names), rows=str(len(rows))), 'Schema/source count mismatch')
        index = {}
        for i, row in enumerate(rows):
            raw_date = row.get('date',row.get('day'))
            d = raw_date.date().isoformat() if isinstance(raw_date,datetime) else raw_date.isoformat() if isinstance(raw_date,date) else independent_day(raw_date)
            check(d not in index, 'Duplicate date in independent read')
            for field in ('symbol','code'):
                check(field not in row or str(row[field]).replace('.','') == symbol, 'Row security conflict')
            index[d] = (i,row)
        for _, observed in sorted(p for p in pairs if p[0] == symbol):
            match = index.get(observed); facts = {}
            if match:
                for kind, fields in spec['aliases'].items():
                    facts[kind] = {}
                    for field in fields:
                        if field not in names: continue
                        value = match[1].get(field)
                        if value is None or (isinstance(value,str) and not value.strip()):
                            observation = dict(state='EMPTY',value=None)
                        else:
                            try:
                                number = Decimal(str(value)); positive = number.is_finite() and number > 0
                            except InvalidOperation:
                                positive = False
                            observation = dict(state='POSITIVE_OBSERVATION' if positive else 'INVALID',value=str(value))
                        facts[kind][field] = observation
                        if observation['state'] == 'POSITIVE_OBSERVATION': field_positive[kind].add((symbol,observed))
            expected_observations.append(dict(symbol=symbol,quote_date=observed,source_file=source['file'],
                source_sha256=source['sha256'],source_row_index=str(match[0]) if match else '',
                observation_state=state if state != 'TABLE_AVAILABLE' else 'EXACT_DATE_OBSERVED' if match else 'EXACT_DATE_ABSENT',
                fields_json=json.dumps(facts,ensure_ascii=False),qualified_limit_reference='False',fill_verified='False'))
    check(observations == expected_observations, 'Exact-date observations do not reproduce')
    catalog = csv_read(spec['event_catalog']); identities = csv_read(spec['identity_intervals']); expected_events = []
    for leg in expected_legs:
        matching = []
        for i, event in enumerate(catalog):
            if event['symbol'] != leg['symbol']: continue
            fields = [f for f in ['record_date','ex_date'] if event[f] and leg['signal_date'] <= event[f] <= leg['quote_date']]
            if fields:
                matching.append(i)
                expected_events.append(dict(original_row_index=leg['original_row_index'],symbol=leg['symbol'],
                    catalog_row_index=str(i),record_date=event['record_date'],ex_date=event['ex_date'],
                    overlapping_date_fields='|'.join(fields),primary_event_verified=event['primary_event_verified'],
                    identity_primary_verified_v13=event['identity_primary_verified_v13'],action_type_v13=event['action_type_v13'],
                    record_date_conflict=event['record_date_conflict'],actual_entitlement_verified='False'))
        leg.update(candidate_events_in_calendar_window=str(len(matching)),
            identity_catalog_rows=str(sum(r['symbol'] == leg['symbol'] for r in identities)),
            **{f:'False' for f in ['identity_continuity_verified','complete_period_rights_verified',
                'original_entry_fill_verified','actual_exit_fill_verified','account_replay_eligible']})
    check(actual_legs == expected_legs and events_actual == expected_events, 'Calendar overlaps or original identities differ')
    expected_counts = dict(diagnostic_legs=232,unique_security_dates=225,target_symbols=len({p[0] for p in pairs}),
        archive_files=len(schemas),archive_family_counts=dict(Counter(r['archive_family'] for r in schemas)),
        source_table_states=dict(Counter(r['table_state'] for r in schemas)),exact_date_source_checks=len(observations),
        observation_states=dict(Counter(r['observation_state'] for r in observations)),
        unique_pairs_with_positive_field={k:len(field_positive[k]) for k in spec['aliases']},
        candidate_event_catalog_rows=len(catalog),candidate_event_leg_overlaps=len(expected_events),
        legs_with_candidate_event_overlap=sum(int(r['candidate_events_in_calendar_window']) > 0 for r in actual_legs),
        unique_overlapping_catalog_events=len({r['catalog_row_index'] for r in expected_events}))
    check(all(summary[k] == v for k,v in expected_counts.items()), 'Summary does not reproduce')
    check(summary['qualified_win_rate'] is None and summary['whole_history_net_metrics'] is None and
          all(summary[k] == 0 for k in ['qualified_limit_references','historical_identity_continuity_certified',
              'complete_period_rights_certified','new_http_requests','new_market_requests','new_fills','new_account_replays']), 'Improper promotion')
    changes = subprocess.check_output(['git','diff','--name-status',spec['preserve_base_commit']],cwd=ROOT,text=True).splitlines()
    check(all(line.startswith('A\t') for line in changes), 'Prior tracked file modified')
    check(digest('research/macos_sim_probe.swift') == spec['unrelated_swift_sha256'], 'Unrelated file changed')
    result = dict(status='PASS_LOCAL_ARCHIVE_CAPABILITY_ONLY_NO_EXECUTION_OR_RIGHTS_CERTIFICATION',
        registration_commit=registration,publication_commit=publication,verified_at=datetime.now(timezone.utc).isoformat(),
        input_fingerprints_checked=len(spec['input_sha256']),new_tests_passed=4,previously_passed_original_tests=10,old_tests_rerun=0,
        **expected_counts,original_860_rows_unchanged=True,all_prior_tracked_files_preserved=True,
        new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,
        qualified_win_rate=None,whole_history_net_metrics=None,
        output_sha256={p.name:digest(p) for p in sorted((ROOT/out).iterdir())})
    with (ROOT/out/'verification.json').open('x') as handle:
        json.dump(result,handle,ensure_ascii=False,indent=2,allow_nan=False); handle.write('\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    run(sys.argv[1])
