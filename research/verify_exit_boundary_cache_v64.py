"""Independently compare sealed evidence bounds with pandas date-only observations."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v64_exit_boundary_cache.json'
IMPL = 'research/asr_v64_exit_boundary_cache.py'
SELF = 'research/verify_exit_boundary_cache_v64.py'
RETRY = 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def rows(path):
    with (ROOT/path).open() as handle:
        return list(csv.DictReader(handle))


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    assert commit and (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    return commit


def verify():
    registration = sealed(SPEC); assert sealed(IMPL) == registration
    verifier_commit = sealed(SELF); spec = read(SPEC); out = spec['output']
    commits = [sealed(out+'/'+name) for name in ['boundary_cache.csv', 'summary.json']]
    assert commits[0] == commits[1] == verifier_commit and commits[0] != registration
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', registration, commits[0]], cwd=ROOT).returncode == 0
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    base = read(spec['base_verification'])
    assert sealed(spec['base_verification']).startswith(spec['base_verification_commit'])
    assert base['status'] == 'PASS' and base['reviewed_dates'] == 220
    assert base['independently_rerendered_pages'] == 211 and base['independent_pdf_quote_checks'] == 552
    assert sealed(spec['base_review']) == base['review_commit']
    assert sealed(spec['base_legs']) == sealed(spec['base_inventory']) == base['result_commit']
    original = rows(spec['base_legs']); actual = rows(out+'/boundary_cache.csv'); summary = read(out+'/summary.json')
    assert len(actual) == len(original) == spec['expected_original_legs'] == 860
    assert summary['registration_commit'] == registration and summary['input_sha256'] == spec['input_sha256']
    assert summary['output_sha256'] == sha(out+'/boundary_cache.csv')
    inventory = {(r['symbol'], r['exact_date']): r for r in rows(spec['base_inventory'])}
    reviews = read(spec['base_review'])['reviewed_dates']
    calendar = pd.read_csv(ROOT/spec['calendar'], usecols=['date']).date
    assert calendar.notna().all() and not calendar.duplicated().any()
    manifest = {r['symbol']: r['bars'] for r in read(spec['bars_manifest'])['results'] if r['ok']}
    old_dates = rows('reports_v3/asr_v64/exit_cache_availability_batch10/availability.csv')
    old_receipt = read('reports_v3/asr_v64/exit_cache_availability_batch10/verification.json')
    assert old_receipt['status'] == 'PASS_CACHE_DATE_INVENTORY_ONLY_NO_EXECUTION_PROOF'
    assert len(old_dates) == 860
    empty = dict(boundary_cache_scope='OUTSIDE_AUDITED_DEFERRED_EXIT_SCOPE',
                 boundary_reference_file='', boundary_reference_index='', boundary_claim_id='',
                 boundary_is_inherited_inventory_metadata='', suspension_start_date='',
                 start_time_local='', start_session_local='', evidence_end_kind='', evidence_bound_date='',
                 announced_resumption_date='', first_cached_date_after_target='',
                 cached_date_on_announced_resumption='', calendar_contains_announced_resumption='',
                 cached_dates_inside_confirmed_suspension='', boundary_cache_relation='',
                 required_next_evidence='', actual_exit_verified='False', fills_created_by_crosscheck='False')
    cache = {}; checked = prior_checked = inherited = intraday = inside_total = calendar_matches = 0
    kinds = Counter(); relations = Counter()
    for old, new, prior in zip(original, actual, old_dates):
        assert set(new) == set(old) | set(empty)
        assert all(new[k] == value for k, value in old.items())
        assert all(prior[k] == value for k, value in old.items()
                   if k not in ['reviewed_primary_state', 'required_execution_constraint'])
        expected = dict(old, **empty)
        if old['required_execution_constraint'] == RETRY:
            checked += 1; assert old['leg'] == 'exit'
            key = old['symbol'], old['exact_benchmark_date']; state = inventory[key]
            expected['boundary_cache_scope'] = 'AUDITED_DEFERRED_EXIT_DATE_CROSSCHECK_ONLY'
            if state['reviewed_primary_state'] == 'PRIMARY_REVIEWED_BOUNDED_SUSPENSION':
                index = int(new['boundary_reference_index']); row = reviews[index]
                assert (row['symbol'], row['exact_date']) == key and len(row['claims']) == 1
                claim = row['claims'][0]
                start, bound, kind = claim['start_date'], claim['end_date'], claim['end_kind']
                expected.update(boundary_reference_file=spec['base_review'], boundary_reference_index=str(index),
                                boundary_claim_id=claim['claim_id'], boundary_is_inherited_inventory_metadata='False',
                                start_time_local=claim.get('start_time_local') or '',
                                start_session_local=claim.get('start_session_local') or '')
            else:
                assert state['reviewed_primary_state'] in (
                    'PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE', 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE')
                inherited += 1; start = state['interval_start']
                if state['interval_resume_exclusive']:
                    kind, bound = 'RESUMPTION_EXCLUSIVE', state['interval_resume_exclusive']
                else:
                    kind, bound = 'CONFIRMED_THROUGH_INCLUSIVE', state['bounded_confirmed_through']
                expected.update(boundary_reference_file=spec['base_inventory'], boundary_is_inherited_inventory_metadata='True')
            assert bound and (not start or start <= key[1])
            assert (key[1] < bound if kind == 'RESUMPTION_EXCLUSIVE' else key[1] <= bound)
            expected.update(suspension_start_date=start, evidence_end_kind=kind, evidence_bound_date=bound)
            source = manifest[old['symbol']]
            assert (source['file'], source['sha256']) == (old['source_file'], old['source_sha256'])
            path = str(Path(spec['bars_root'])/source['file'])
            assert spec['input_sha256'][path] == source['sha256']
            if path not in cache:
                dates = pd.read_parquet(ROOT/path, columns=['date']).date
                assert dates.notna().all() and not dates.duplicated().any() and dates.is_monotonic_increasing
                cache[path] = dates
            dates = cache[path]
            dates = dates[(dates > pd.Timestamp(key[1])) & (dates <= pd.Timestamp(spec['snapshot_end']))]
            first = dates.min().date().isoformat() if len(dates) else ''
            expected['first_cached_date_after_target'] = first
            if kind == 'RESUMPTION_EXCLUSIVE':
                present = bool(dates.eq(pd.Timestamp(bound)).any()); calendar_present = bool(calendar.eq(bound).any())
                inside = int(dates.lt(pd.Timestamp(bound)).sum())
                comparison = ('NO_LATER_CACHED_DATE' if not first else
                              'FIRST_CACHED_DATE_EQUALS_ANNOUNCED_RESUMPTION' if first == bound else
                              'FIRST_CACHED_DATE_AFTER_ANNOUNCED_RESUMPTION' if first > bound else
                              'FIRST_CACHED_DATE_BEFORE_ANNOUNCED_RESUMPTION')
                expected.update(announced_resumption_date=bound, cached_date_on_announced_resumption=str(present),
                                calendar_contains_announced_resumption=str(calendar_present),
                                boundary_cache_relation=comparison,
                                required_next_evidence='ROW_STATUS_ST_IDENTITY_LIMITS_LIQUIDITY_HOLDINGS_AND_SETTLEMENT')
                calendar_matches += calendar_present
            else:
                assert kind == 'CONFIRMED_THROUGH_INCLUSIVE'
                inside = int(dates.le(pd.Timestamp(bound)).sum())
                expected.update(boundary_cache_relation='ONLY_DATED_SUSPENSION_CONFIRMATION_NO_FORMAL_RESUMPTION',
                                required_next_evidence='FORMAL_RESUMPTION_OR_FURTHER_DATED_STATE_THEN_EXECUTION_CHECKS')
            expected['cached_dates_inside_confirmed_suspension'] = str(inside)
            inside_total += inside; intraday += bool(expected['start_time_local'] or expected['start_session_local'])
            kinds[kind] += 1; relations[expected['boundary_cache_relation']] += 1
        if prior['required_execution_constraint'] == RETRY:
            assert old['required_execution_constraint'] == RETRY
            assert expected['first_cached_date_after_target'] == prior['first_cached_later_date']
            prior_checked += 1
        assert new == expected, (old['symbol'], old['exact_benchmark_date'])
    assert checked == spec['expected_deferred_exits'] == summary['deferred_exit_legs'] == 170
    assert prior_checked == old_receipt['independently_checked_deferred_exit_legs'] == 157
    assert summary['unique_cached_sources'] == len(cache)
    assert summary['boundary_kind_counts'] == dict(kinds) and summary['relation_counts'] == dict(relations)
    assert summary['inherited_inventory_metadata_legs'] == inherited
    assert summary['rows_with_intraday_start_precision'] == intraday
    assert summary['cached_dates_inside_confirmed_suspension'] == inside_total
    assert summary['read_parquet_columns'] == ['date']
    for key in ['new_price_observations', 'new_fills', 'new_account_replays', 'new_http_requests']:
        assert summary[key] == 0
    assert summary['original_target_dates_replaced'] is summary['source_state_claims_changed'] is False
    assert summary['announcement_or_cache_date_does_not_certify_execution'] is True
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert sha('research/macos_sim_probe.swift') == 'e8e18b8080fee29c765e746fed4707d086ecb5498e781940ee12025e1ebcba6b'
    changes = subprocess.check_output(['git', 'diff', '--name-status',
                                     'ab5429b6678a50c6f9c933a37ec97bc33d2bfa42'], cwd=ROOT, text=True).splitlines()
    assert all(line.startswith('A\t') for line in changes)
    receipt = dict(status='PASS_BOUNDARY_CACHE_DATES_ONLY_NO_EXECUTION_OR_SETTLEMENT_PROOF',
                   registration_commit=registration, publication_commit=commits[0], verifier_commit=verifier_commit,
                   verifier_sha256=sha(SELF), original_legs_preserved=860,
                   independently_checked_deferred_exit_legs=checked, independently_read_cached_sources=len(cache),
                   preserved_prior_date_inventory_legs=prior_checked, boundary_kind_counts=dict(kinds),
                   relation_counts=dict(relations), inherited_inventory_metadata_legs=inherited,
                   intraday_precision_rows_preserved=intraday, cached_dates_inside_confirmed_suspension=inside_total,
                   announced_resumption_dates_in_benchmark_calendar=calendar_matches,
                   method='Independent pandas date-only boolean filters,min,equality,and counts;no production crosscheck imported.',
                   all_prior_tracked_files_preserved=True,
                   output_sha256={name:sha(out+'/'+name) for name in ['boundary_cache.csv', 'summary.json']},
                   new_price_observations=0, new_fills=0, new_account_replays=0, new_http_requests=0,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    with (ROOT/out/'verification.json').open('x') as handle:
        json.dump(receipt, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    verify()
