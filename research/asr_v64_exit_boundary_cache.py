"""Cross-check audited suspension bounds with cached dates, never with prices or fills."""
from bisect import bisect_left, bisect_right
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v64_exit_boundary_cache.json'
SOURCE = 'research/asr_v64_exit_boundary_cache.py'
RETRY = 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'


def digest(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def rows(path):
    with (ROOT/path).open() as handle:
        return list(csv.DictReader(handle))


def run():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    assert commit, 'Commit the protocol and implementation before reading cached dates'
    for path in (SPEC, SOURCE):
        assert (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    spec = read(SPEC)
    for path, expected in spec['input_sha256'].items():
        assert digest(path) == expected, path
    receipt = read(spec['base_verification'])
    assert receipt['status'] == 'PASS' and receipt['reviewed_dates'] == 220
    assert receipt['original_legs_preserved'] == 860
    original = rows(spec['base_legs'])
    inventory = {(r['symbol'], r['exact_date']): r for r in rows(spec['base_inventory'])}
    reviewed = read(spec['base_review'])['reviewed_dates']
    reviews = {(r['symbol'], r['exact_date']): (i, r) for i, r in enumerate(reviewed)}
    calendar = [r['date'] for r in rows(spec['calendar'])]
    assert calendar == sorted(set(calendar))
    calendar = set(calendar)
    dates, output = {}, []
    for leg in original:
        row = dict(leg, boundary_cache_scope='OUTSIDE_AUDITED_DEFERRED_EXIT_SCOPE',
                   boundary_reference_file='', boundary_reference_index='', boundary_claim_id='',
                   boundary_is_inherited_inventory_metadata='', suspension_start_date='',
                   start_time_local='', start_session_local='', evidence_end_kind='', evidence_bound_date='',
                   announced_resumption_date='', first_cached_date_after_target='',
                   cached_date_on_announced_resumption='', calendar_contains_announced_resumption='',
                   cached_dates_inside_confirmed_suspension='', boundary_cache_relation='',
                   required_next_evidence='', actual_exit_verified=False, fills_created_by_crosscheck=False)
        if leg['required_execution_constraint'] == RETRY:
            assert leg['leg'] == 'exit'
            key = leg['symbol'], leg['exact_benchmark_date']
            state = inventory[key]
            index, review = reviews.get(key, ('', {'claims': []}))
            if state['reviewed_primary_state'] == 'PRIMARY_REVIEWED_BOUNDED_SUSPENSION':
                assert len(review['claims']) == 1
                claim = review['claims'][0]
                start, bound, kind = claim['start_date'], claim['end_date'], claim['end_kind']
                row.update(boundary_reference_file=spec['base_review'], boundary_reference_index=index,
                           boundary_claim_id=claim['claim_id'], boundary_is_inherited_inventory_metadata=False,
                           start_time_local=claim.get('start_time_local') or '',
                           start_session_local=claim.get('start_session_local') or '')
            else:
                assert state['reviewed_primary_state'] in (
                    'PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE', 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE')
                start = state['interval_start']
                bound = state['interval_resume_exclusive'] or state['bounded_confirmed_through']
                kind = 'RESUMPTION_EXCLUSIVE' if state['interval_resume_exclusive'] else 'CONFIRMED_THROUGH_INCLUSIVE'
                row.update(boundary_reference_file=spec['base_inventory'],
                           boundary_is_inherited_inventory_metadata=True)
            assert kind in ('RESUMPTION_EXCLUSIVE', 'CONFIRMED_THROUGH_INCLUSIVE') and bound
            assert (not start or start <= key[1]) and (key[1] < bound if kind == 'RESUMPTION_EXCLUSIVE' else key[1] <= bound)
            path = str(Path(spec['bars_root'])/leg['source_file'])
            assert spec['input_sha256'][path] == leg['source_sha256']
            if path not in dates:
                values = pq.read_table(ROOT/path, columns=['date']).column('date').to_pylist()
                days = [v.date().isoformat() for v in values]
                assert days == sorted(set(days))
                dates[path] = [d for d in days if d <= spec['snapshot_end']]
            days = dates[path]
            later = days[bisect_right(days, key[1]):]
            first = later[0] if later else ''
            row.update(boundary_cache_scope='AUDITED_DEFERRED_EXIT_DATE_CROSSCHECK_ONLY',
                       suspension_start_date=start, evidence_end_kind=kind, evidence_bound_date=bound,
                       first_cached_date_after_target=first)
            if kind == 'RESUMPTION_EXCLUSIVE':
                relation = ('NO_LATER_CACHED_DATE' if not first else
                            'FIRST_CACHED_DATE_BEFORE_ANNOUNCED_RESUMPTION' if first < bound else
                            'FIRST_CACHED_DATE_EQUALS_ANNOUNCED_RESUMPTION' if first == bound else
                            'FIRST_CACHED_DATE_AFTER_ANNOUNCED_RESUMPTION')
                row.update(announced_resumption_date=bound, cached_date_on_announced_resumption=bound in days,
                           calendar_contains_announced_resumption=bound in calendar,
                           cached_dates_inside_confirmed_suspension=bisect_left(later, bound),
                           boundary_cache_relation=relation,
                           required_next_evidence='ROW_STATUS_ST_IDENTITY_LIMITS_LIQUIDITY_HOLDINGS_AND_SETTLEMENT')
            else:
                row.update(cached_dates_inside_confirmed_suspension=bisect_right(later, bound),
                           boundary_cache_relation='ONLY_DATED_SUSPENSION_CONFIRMATION_NO_FORMAL_RESUMPTION',
                           required_next_evidence='FORMAL_RESUMPTION_OR_FURTHER_DATED_STATE_THEN_EXECUTION_CHECKS')
        output.append(row)
    selected = [r for r in output if r['required_execution_constraint'] == RETRY]
    assert len(output) == spec['expected_original_legs'] == 860
    assert len(selected) == spec['expected_deferred_exits'] == 170
    out = ROOT/spec['output']; out.mkdir(parents=True, exist_ok=False)
    target = out/'boundary_cache.csv'
    with target.open('x', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(output[0]), lineterminator='\n')
        writer.writeheader(); writer.writerows(output)
    summary = dict(status='BOUNDARY_DATE_CROSSCHECK_ONLY_EXECUTION_AND_SETTLEMENT_UNVERIFIED',
                   registration_commit=commit, base_reviewed_dates=220, original_legs_preserved=len(output),
                   deferred_exit_legs=len(selected), unique_cached_sources=len(dates),
                   boundary_kind_counts=dict(Counter(r['evidence_end_kind'] for r in selected)),
                   relation_counts=dict(Counter(r['boundary_cache_relation'] for r in selected)),
                   inherited_inventory_metadata_legs=sum(r['boundary_is_inherited_inventory_metadata'] is True for r in selected),
                   rows_with_intraday_start_precision=sum(bool(r['start_time_local'] or r['start_session_local']) for r in selected),
                   cached_dates_inside_confirmed_suspension=sum(r['cached_dates_inside_confirmed_suspension'] for r in selected),
                   read_parquet_columns=['date'], input_sha256=spec['input_sha256'],
                   output_sha256=digest(target.relative_to(ROOT)),
                   announcement_or_cache_date_does_not_certify_execution=True,
                   original_target_dates_replaced=False, source_state_claims_changed=False,
                   new_price_observations=0, new_fills=0, new_account_replays=0, new_http_requests=0,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    with (out/'summary.json').open('x') as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps({k:v for k,v in summary.items() if k != 'input_sha256'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
