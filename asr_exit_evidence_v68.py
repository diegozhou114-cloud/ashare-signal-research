"""Extend audited deferred-exit observations without creating executable prices."""
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime
import csv
import gzip
import json
import math
from pathlib import Path
import sys

import pyarrow.parquet as pq

from asr_evidence_merge_v67 import ROOT, csv_rows, read, require, sealed, sha

RETRY = 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'
OBSERVATION_FIELDS = ['raw_open_observed', 'provider_is_suspended', 'provider_is_st',
    'candidate_interval_observed', 'pit_eligibility_observed', 'raw_archive_file',
    'raw_archive_sha256', 'raw_preclose_field_present', 'raw_preclose_nonempty',
    'raw_preclose_observed', 'explicit_limit_fields_available', 'opening_observation_status']


def identity(row):
    return tuple(row[k] for k in ('signal_date', 'symbol', 'leg', 'exact_benchmark_date'))


def select_bound(leg, inventory, primary, supplement):
    key = leg['symbol'], leg['exact_benchmark_date']
    state = leg['merged_primary_state']
    if state in ('PRIMARY_REVIEWED_BOUNDED_SUSPENSION', 'SUPPLEMENT_REVIEWED_BOUNDED_SUSPENSION'):
        origin = 'SUPPLEMENT' if state.startswith('SUPPLEMENT') else 'PRIMARY'
        row = (supplement if origin == 'SUPPLEMENT' else primary)[key]
        require(len(row['claims']) == 1, 'Ambiguous exit boundary')
        c = row['claims'][0]
        if origin == 'SUPPLEMENT':
            require(c['claim_id'] == leg['supplemental_claim_ids'] and
                    leg['supplemental_open_suspension_proven'] == 'True', 'Unproved supplemental opening constraint')
        start, end, kind = c['start_date'], c['end_date'], c['end_kind']
        claim_id = c['claim_id']
        clock, session = c.get('start_time_local') or '', c.get('start_session_local') or ''
        precision = c.get('start_precision', '')
    else:
        require(state in ('PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE',
                          'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE'), 'No audited exit boundary')
        r = inventory[key]
        start = r['interval_start']
        end = r['interval_resume_exclusive'] or r['bounded_confirmed_through']
        kind = 'RESUMPTION_EXCLUSIVE' if r['interval_resume_exclusive'] else 'CONFIRMED_THROUGH_INCLUSIVE'
        origin, claim_id, clock, session, precision = 'INHERITED_INVENTORY', '', '', '', ''
    require(kind in ('RESUMPTION_EXCLUSIVE', 'CONFIRMED_THROUGH_INCLUSIVE') and end,
            'Missing or unsupported audited bound')
    day = key[1]
    require((not start or start <= day) and (day < end if kind == 'RESUMPTION_EXCLUSIVE' else day <= end),
            'Target outside audited bound')
    return dict(exit_evidence_origin=origin, exit_claim_id=claim_id, exit_start_date=start,
        exit_start_time_local=clock, exit_start_session_local=session, exit_start_precision=precision,
        exit_bound_kind=kind, exit_bound_date=end)


def date_facts(days, target, bound, kind, calendar):
    require(days == sorted(set(days)), 'Duplicate or unordered cached dates')
    later = days[bisect_right(days, target):]
    first = later[0] if later else ''
    formal = kind == 'RESUMPTION_EXCLUSIVE'
    require(formal or kind == 'CONFIRMED_THROUGH_INCLUSIVE', 'Unsupported bound kind')
    relation = ('ONLY_DATED_SUSPENSION_CONFIRMATION_NO_FORMAL_RESUMPTION' if not formal else
        'NO_LATER_CACHED_DATE' if not first else
        'FIRST_CACHED_DATE_BEFORE_ANNOUNCED_RESUMPTION' if first < bound else
        'FIRST_CACHED_DATE_EQUALS_ANNOUNCED_RESUMPTION' if first == bound else
        'FIRST_CACHED_DATE_AFTER_ANNOUNCED_RESUMPTION')
    return dict(first_cached_date_after_target=first,
        cached_date_on_announced_resumption=(bound in days) if formal else '',
        calendar_contains_announced_resumption=(bound in calendar) if formal else '',
        cached_dates_inside_confirmed_suspension=(bisect_left(later, bound) if formal else bisect_right(later, bound)),
        boundary_cache_relation=relation)


def opening_values(current, raw, source, schema):
    require(current is not None and raw is not None, 'Exact opening observation missing')
    p = current['raw_open']
    positive = p is not None and math.isfinite(p) and p > 0
    if positive:
        require(float(raw['open']) == p, 'Archived and normalized opening prices disagree')
    status = ('NONPOSITIVE_OR_MISSING_RAW_OPEN' if not positive else
        'PROVIDER_SUSPENDED_OR_UNKNOWN' if current['is_suspended'] is not False else
        'POSITIVE_OPEN_PROVIDER_NOT_SUSPENDED_EXECUTION_UNVERIFIED')
    previous = raw.get('preclose')
    return dict(raw_open_observed=p, provider_is_suspended=current['is_suspended'],
        provider_is_st=current['is_st'], candidate_interval_observed=current['candidate_interval'],
        pit_eligibility_observed=current['pit_eligible'], raw_archive_file=source['raw_file'],
        raw_archive_sha256=source['raw_sha256'], raw_preclose_field_present='preclose' in raw,
        raw_preclose_nonempty=previous is not None and str(previous).strip() != '',
        raw_preclose_observed=previous,
        explicit_limit_fields_available=all(k in schema for k in ('limit_up', 'limit_down', 'limit_reference')),
        opening_observation_status=status)


def run(spec_path):
    commit = sealed(spec_path)
    spec = read(spec_path)
    for p, h in spec['input_sha256'].items():
        require(sha(p) == h, 'Changed registered input: ' + p)
    for p, h in spec['implementation_sha256'].items():
        sealed(p); require(sha(p) == h, 'Changed tested implementation')
    tests = read(spec['test_receipt']); sealed(spec['test_receipt'])
    require(tests['status'] == 'PASS' and tests['exit_code'] == 0 and
            tests['implementation_sha256'] == spec['implementation_sha256'], 'Missing tested implementation receipt')
    require(tests['spec_sha256'] == sha(spec_path), 'Tests reference a different protocol')
    require(read(spec['merged_receipt'])['status'] == 'PASS_EVIDENCE_MERGE_ONLY', 'Merge not audited')
    for key, expected in [('merged_receipt', 'PASS_EVIDENCE_MERGE_ONLY'),
            ('previous_boundary_receipt', 'PASS_BOUNDARY_CACHE_DATES_ONLY_NO_EXECUTION_OR_SETTLEMENT_PROOF'),
            ('previous_open_receipt', 'PASS_EXACT_OPEN_OBSERVATIONS_ONLY_EXECUTION_UNVERIFIED')]:
        path = spec[key]; sealed(path); receipt = read(path)
        require(receipt['status'] == expected, 'Unverified prerequisite')
        for name, h in receipt['output_sha256'].items():
            require(sha(Path(path).parent/name) == h, 'Prior audited output changed')
    original = csv_rows(spec['merged_legs'])
    previous = csv_rows(spec['previous_boundary_rows'])
    prior_opens = csv_rows(spec['previous_open_rows'])
    require(len(original) == len(previous) == len(prior_opens) == 860, 'Changed leg denominator')
    require(all(identity(a) == identity(b) == identity(c) for a, b, c in zip(original, previous, prior_opens)),
            'Prior observation identity/order mismatch')
    inventory = {(r['symbol'], r['exact_date']): r for r in csv_rows(spec['merged_inventory'])}
    primary, supplement = [{(r['symbol'], r['exact_date']): r for r in read(spec[k])['reviewed_dates']}
                           for k in ('primary_review', 'supplement_review')]
    calendar = {r['date'] for r in csv_rows(spec['calendar'])}
    dates, quotes, raw_rows, output = {}, {}, {}, []
    for leg, old, prior in zip(original, previous, prior_opens):
        row = dict(leg, **{k: '' for k in spec['added_fields']})
        row.update(exit_scope='OUTSIDE_DEFERRED_EXIT_SCOPE', actual_exit_verified=False,
            limits_verified=False, trade_eligibility_verified=False, opening_time_source_publication_verified=False,
            fills_created_by_exit_probe=False)
        if leg['merged_required_execution_constraint'] != RETRY:
            output.append(row); continue
        require(leg['leg'] == 'exit', 'Retry constraint on a non-exit leg')
        bound = select_bound(leg, inventory, primary, supplement)
        row.update(bound, exit_scope='AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY')
        source = spec['sources'][leg['symbol']]
        require(source['bars_file'] == str(Path(spec['bars_root'])/leg['source_file']) and
                source['bars_sha256'] == leg['source_sha256'], 'Wrong source for original exit leg')
        formal = bound['exit_bound_kind'] == 'RESUMPTION_EXCLUSIVE'
        day = bound['exit_bound_date']
        if old['required_execution_constraint'] == RETRY:
            require(all(old[a] == bound[b] for a, b in [('suspension_start_date', 'exit_start_date'),
                ('evidence_end_kind', 'exit_bound_kind'), ('evidence_bound_date', 'exit_bound_date')]),
                'An existing audited boundary changed')
            row.update({k: old[k] for k in spec['date_fact_fields']})
            row['boundary_observation_method'] = 'REUSED_AUDITED_BATCH11'
        else:
            path = source['bars_file']
            if path not in dates:
                ds = [d.date().isoformat() for d in pq.read_table(ROOT/path, columns=['date']).column('date').to_pylist()]
                require(ds == sorted(set(ds)), 'Unordered or duplicate source dates')
                dates[path] = [d for d in ds if d <= spec['snapshot_end']]
            row.update(date_facts(dates[path], leg['exact_benchmark_date'], day, bound['exit_bound_kind'], calendar))
            row['boundary_observation_method'] = 'NEW_CACHED_DATE_COLUMN_CHECK'
        mode = 'NO_FORMAL_RESUMPTION_NOT_PROBED'
        if formal and row['cached_date_on_announced_resumption'] in (True, 'True'):
            require(day <= spec['snapshot_end'], 'Observation after frozen snapshot')
            row['opening_observation_date'] = day
            if prior['opening_probe_scope'] == 'EXACT_ANNOUNCED_RESUMPTION_OPEN_OBSERVATION_ONLY':
                require(prior['opening_observation_date'] == day, 'Prior opening date changed')
                row.update({k: prior[k] for k in OBSERVATION_FIELDS})
                mode = 'REUSED_AUDITED_BATCH11'
            else:
                mode = 'NEW_EXACT_RESUMPTION_OPEN_OBSERVATION'
                key = leg['symbol'], day
                if key not in quotes:
                    records = pq.read_table(ROOT/source['bars_file'], columns=spec['parquet_columns'],
                        filters=[('date', '=', datetime.fromisoformat(day))]).to_pylist()
                    require(len(records) == 1, 'Missing or duplicate exact opening row')
                    quotes[key] = records[0]
                symbol = leg['symbol']
                if symbol not in raw_rows:
                    raw = json.loads(gzip.decompress((ROOT/source['raw_file']).read_bytes()))
                    require(raw['symbol'] == symbol and raw['source'] == source['price_source'], 'Wrong raw source identity')
                    names = raw['fields']; require(len(names) == len(set(names)), 'Duplicate raw field')
                    indexed = {}
                    for values in raw['rows']:
                        require(len(values) == len(names), 'Malformed raw row')
                        r = dict(zip(names, values))
                        require(r['code'] == symbol[:2] + '.' + symbol[2:] and r['date'] not in indexed,
                                'Wrong or duplicate raw identity')
                        indexed[r['date']] = r
                    raw_rows[symbol] = indexed
                require(day in raw_rows[symbol], 'Exact archived raw row missing')
                schema = pq.ParquetFile(ROOT/source['bars_file']).schema_arrow.names
                row.update(opening_values(quotes[key], raw_rows[symbol][day], source, schema))
        elif formal:
            mode = 'ANNOUNCED_RESUMPTION_ROW_MISSING_NOT_PROBED'
        row['opening_observation_method'] = mode
        output.append(row)
    selected = [r for r in output if r['exit_scope'] != 'OUTSIDE_DEFERRED_EXIT_SCOPE']
    require(len(selected) == spec['expected_deferred_exits'] == 232, 'Changed registered exit scope')
    require(sum(r['boundary_observation_method'] == 'REUSED_AUDITED_BATCH11' for r in selected) == 170 and
            sum(r['opening_observation_method'] == 'REUSED_AUDITED_BATCH11' for r in selected) == 81,
            'Prior certified observations were dropped or replaced')
    out = ROOT/spec['output']; out.mkdir(parents=True, exist_ok=False)
    with (out/'exit_observations.csv').open('x', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(output[0]), lineterminator='\n'); w.writeheader(); w.writerows(output)
    summary = dict(status='PAPER_ONLY_BLOCKED', registration_commit=commit, original_legs_preserved=860,
        deferred_exit_legs=232, boundary_kind_counts=dict(Counter(r['exit_bound_kind'] for r in selected)),
        boundary_method_counts=dict(Counter(r['boundary_observation_method'] for r in selected)),
        opening_method_counts=dict(Counter(r['opening_observation_method'] for r in selected)),
        opening_status_counts=dict(Counter(r['opening_observation_status'] for r in selected if r['opening_observation_date'])),
        newly_read_date_sources=len(dates), newly_read_raw_sources=len(raw_rows), new_unique_opening_observations=len(quotes),
        reused_opening_observation_legs=81, reused_boundary_observation_legs=170,
        original_target_dates_replaced=False, old_source_values_or_model_parameters_changed=False,
        new_http_requests=0, new_market_requests=0, actual_exits_verified=0, new_fills=0, new_account_replays=0,
        qualified_win_rate=None, whole_history_net_metrics=None,
        output_sha256=sha((out/'exit_observations.csv').relative_to(ROOT)))
    with (out/'summary.json').open('x') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run(sys.argv[1])
