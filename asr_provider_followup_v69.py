"""Observe archived provider trading after an audited bound, without inferring fills."""
from collections import Counter
from datetime import date, datetime
import csv
import gzip
import json
from pathlib import Path
import sys

import pyarrow.parquet as pq

from asr_evidence_merge_v67 import ROOT, csv_rows, read, require, sealed, sha
from asr_exit_evidence_v68 import OBSERVATION_FIELDS, opening_values


def status_lookup(payload, symbol):
    require(payload['source'] == 'baostock_historical_status' and payload['symbol'] == symbol and
            payload['error_code'] == '0', 'Wrong or failed provider source')
    names = payload['fields']
    require(len(names) == len(set(names)) and {'date', 'code', 'tradestatus', 'isST'} <= set(names),
            'Malformed provider schema')
    result = {}
    for i, values in enumerate(payload['rows']):
        require(len(values) == len(names), 'Malformed provider row')
        row = dict(zip(names, values)); day = row['date']
        require(date.fromisoformat(day).isoformat() == day and row['code'] == symbol[:2]+'.'+symbol[2:],
                'Wrong provider date/security')
        require(day not in result, 'Duplicate provider date')
        result[day] = dict(provider_row_index=i, provider_tradestatus=row['tradestatus'], provider_is_st=row['isST'])
    return result


def scan(calendar, bound, lookup):
    require(calendar == sorted(set(calendar)), 'Unordered or duplicate benchmark sessions')
    trace = []
    for day in calendar:
        if day <= bound:
            continue
        current = lookup.get(day)
        flag = current['provider_tradestatus'] if current else ''
        state = ('PROVIDER_REPORTED_TRADING' if flag == '1' else 'PROVIDER_REPORTED_NO_TRADE' if flag == '0' else
                 'PROVIDER_STATUS_ROW_ABSENT' if current is None else 'UNKNOWN_PROVIDER_TRADE_FLAG')
        trace.append(dict(scan_date=day, scan_state=state, provider_row_index=current['provider_row_index'] if current else '',
            provider_tradestatus=flag, provider_is_st=current['provider_is_st'] if current else ''))
        if flag == '1':
            break
    unknown = [r for r in trace if r['scan_state'] in ('PROVIDER_STATUS_ROW_ABSENT', 'UNKNOWN_PROVIDER_TRADE_FLAG')]
    trade = trace[-1]['scan_date'] if trace and trace[-1]['provider_tradestatus'] == '1' else ''
    state = ('PROVIDER_TRADE_SEEN_AFTER_UNKNOWN_STATUS_DATES' if unknown else
             'PROVIDER_TRADE_AFTER_EXPLICIT_NO_TRADE_OR_BOUND') if trade else (
             'NO_LATER_BENCHMARK_SESSION' if not trace else 'NO_PROVIDER_TRADE_AND_STATUS_GAPS' if unknown else
             'NO_PROVIDER_TRADE_BY_SNAPSHOT')
    return dict(followup_state=state, first_provider_trade_date=trade, scanned_sessions=len(trace),
        explicit_no_trade_sessions=sum(r['provider_tradestatus'] == '0' for r in trace),
        unknown_status_sessions=len(unknown), first_unknown_status_date=unknown[0]['scan_date'] if unknown else '',
        last_scanned_session=trace[-1]['scan_date'] if trace else ''), trace


def run(spec_path):
    registration = sealed(spec_path); spec = read(spec_path)
    for p, h in spec['input_sha256'].items():
        require(sha(p) == h, 'Changed registered input: '+p)
    for p, h in spec['implementation_sha256'].items():
        sealed(p); require(sha(p) == h, 'Changed tested implementation')
    tests = read(spec['test_receipt']); sealed(spec['test_receipt'])
    require(tests['status'] == 'PASS' and tests['exit_code'] == 0 and tests['spec_sha256'] == sha(spec_path) and
            tests['implementation_sha256'] == spec['implementation_sha256'], 'Missing passing test receipt')
    receipt = read(spec['previous_receipt']); sealed(spec['previous_receipt'])
    require(receipt['status'] == 'PASS_DEFERRED_EXIT_OBSERVATIONS_ONLY_EXECUTION_UNVERIFIED', 'Previous evidence not audited')
    for name, h in receipt['output_sha256'].items():
        require(sha(Path(spec['previous_receipt']).parent/name) == h, 'Changed previous audited output')
    original = csv_rows(spec['previous_rows']); calendar = [r['date'] for r in csv_rows(spec['calendar'])]
    calendar = [d for d in calendar if d <= spec['snapshot_end']]
    output, traces, statuses, prices, raw_prices, unique_quotes = [], [], {}, {}, {}, set()
    for index, old in enumerate(original):
        row = dict(old, **{k:'' for k in spec['added_fields']})
        row.update(followup_scope='OUTSIDE_REGISTERED_PROVIDER_SCAN', official_resumption_verified_by_provider=False,
            first_executable_exit_verified=False, limits_verified_by_followup=False, fills_created_by_followup=False)
        if old['opening_observation_method'] != 'NO_FORMAL_RESUMPTION_NOT_PROBED':
            output.append(row); continue
        require(old['leg'] == 'exit' and old['exit_bound_kind'] == 'CONFIRMED_THROUGH_INCLUSIVE', 'Wrong follow-up scope')
        source = spec['sources'][old['symbol']]
        require(source['bars_file'] == str(Path(spec['bars_root'])/old['source_file']) and
                source['bars_sha256'] == old['source_sha256'], 'Wrong original quote source')
        symbol = old['symbol']
        if symbol not in statuses:
            statuses[symbol] = status_lookup(json.loads(gzip.decompress((ROOT/source['status_file']).read_bytes())), symbol)
        facts, trace = scan(calendar, old['exit_bound_date'], statuses[symbol])
        row.update(facts, followup_scope='PROVIDER_STATUS_AFTER_INCLUSIVE_BOUND_ONLY',
            provider_followup_source=source['status_file'], provider_followup_sha256=source['status_sha256'],
            followup_quote_status='NO_PROVIDER_TRADE_OBSERVED')
        for r in trace:
            traces.append(dict(original_row_index=index, signal_date=old['signal_date'], symbol=symbol,
                original_target_date=old['exact_benchmark_date'], source_file=source['status_file'], **r))
        day = facts['first_provider_trade_date']
        if day:
            unique_quotes.add((symbol, day))
            key = symbol, day
            if key not in prices:
                prices[key] = pq.read_table(ROOT/source['bars_file'], columns=spec['parquet_columns'],
                    filters=[('date', '=', datetime.fromisoformat(day))]).to_pylist()
            records = prices[key]; require(len(records) <= 1, 'Duplicate exact quote row')
            row['followup_quote_status'] = 'EXACT_QUOTE_ROW_MISSING'
            if records:
                if symbol not in raw_prices:
                    raw = json.loads(gzip.decompress((ROOT/source['raw_file']).read_bytes()))
                    require(raw['symbol'] == symbol and raw['source'] == source['price_source'], 'Wrong archived price source')
                    fields = raw['fields']; require(len(fields) == len(set(fields)), 'Duplicate price field')
                    lookup = {}
                    for values in raw['rows']:
                        require(len(values) == len(fields), 'Malformed price row')
                        r = dict(zip(fields, values))
                        require(r['code'] == symbol[:2]+'.'+symbol[2:] and r['date'] not in lookup, 'Wrong or duplicate archived price identity')
                        lookup[r['date']] = r
                    raw_prices[symbol] = lookup
                row['followup_quote_status'] = 'EXACT_ARCHIVED_PRICE_ROW_MISSING'
                if day in raw_prices[symbol]:
                    current = records[0]
                    values = opening_values(current, raw_prices[symbol][day], source,
                        pq.ParquetFile(ROOT/source['bars_file']).schema_arrow.names)
                    row.update({'followup_'+k:v for k, v in values.items()})
                    st = statuses[symbol][day]['provider_is_st']
                    expected_st = False if st == '0' else True if st == '1' else None
                    row['followup_quote_status'] = ('EXACT_PROVIDER_TRADE_QUOTE_ROW_EXECUTION_UNVERIFIED'
                        if current['is_suspended'] is False and current['is_st'] is expected_st else
                        'NORMALIZED_PROVIDER_STATUS_CONFLICT')
        output.append(row)
    selected = [r for r in output if r['followup_scope'] != 'OUTSIDE_REGISTERED_PROVIDER_SCAN']
    require(len(output) == 860 and len(selected) == spec['expected_targets'] == 114, 'Changed registered denominator')
    out = ROOT/spec['output']; out.mkdir(parents=True, exist_ok=False)
    for name, records, columns in [('provider_followup.csv', output, list(output[0])),
                                  ('status_scan.csv', traces, spec['trace_fields'])]:
        with (out/name).open('x', newline='') as f:
            w = csv.DictWriter(f, fieldnames=columns, lineterminator='\n'); w.writeheader(); w.writerows(records)
    summary = dict(status='PAPER_ONLY_BLOCKED', registration_commit=registration, original_legs_preserved=860,
        provider_followup_legs=114, status_sources_read=len(statuses), archived_price_sources_read=len(raw_prices),
        scanned_session_rows=len(traces), unique_candidate_quote_dates=len(unique_quotes),
        followup_state_counts=dict(Counter(r['followup_state'] for r in selected)),
        followup_quote_status_counts=dict(Counter(r['followup_quote_status'] for r in selected)),
        quote_observation_state_counts=dict(Counter(r['followup_opening_observation_status'] for r in selected if r['followup_raw_archive_file'])),
        original_target_dates_replaced=False, official_primary_states_changed=False, model_or_selection_changed=False,
        new_http_requests=0, new_market_requests=0, new_fills=0, new_account_replays=0,
        qualified_win_rate=None, whole_history_net_metrics=None,
        output_sha256={n:sha((out/n).relative_to(ROOT)) for n in ['provider_followup.csv', 'status_scan.csv']})
    with (out/'summary.json').open('x') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run(sys.argv[1])
