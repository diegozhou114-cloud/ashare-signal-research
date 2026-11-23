"""Independently verify all merged legs, reused evidence and new exact observations."""
from collections import Counter
import csv
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
RETRY = 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'


def read(p):
    return json.loads((ROOT/p).read_text())


def rows(p):
    with (ROOT/p).open() as f:
        return list(csv.DictReader(f))


def sha(p):
    return hashlib.sha256((ROOT/p).read_bytes()).hexdigest()


def sealed(p):
    c = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(p)], cwd=ROOT, text=True).strip()
    assert c and (ROOT/p).read_bytes() == subprocess.check_output(['git', 'show', c + ':' + str(p)], cwd=ROOT), p
    return c


def cell(x):
    return '' if x is None else str(x)


def audit(spec_path):
    registration = sealed(spec_path); spec = read(spec_path)
    for p, h in spec['input_sha256'].items():
        assert sha(p) == h, p
    for p, h in spec['implementation_sha256'].items():
        sealed(p); assert sha(p) == h, p
    tests = read(spec['test_receipt']); sealed(spec['test_receipt'])
    assert tests['status'] == 'PASS' and tests['exit_code'] == 0
    assert tests['implementation_sha256'] == spec['implementation_sha256']
    assert tests['spec_sha256'] == sha(spec_path)
    for p, status in [(spec['merged_receipt'], 'PASS_EVIDENCE_MERGE_ONLY'),
        (spec['previous_boundary_receipt'], 'PASS_BOUNDARY_CACHE_DATES_ONLY_NO_EXECUTION_OR_SETTLEMENT_PROOF'),
        (spec['previous_open_receipt'], 'PASS_EXACT_OPEN_OBSERVATIONS_ONLY_EXECUTION_UNVERIFIED')]:
        sealed(p); receipt = read(p); assert receipt['status'] == status
        for name, h in receipt['output_sha256'].items():
            assert sha(Path(p).parent/name) == h
    original = rows(spec['merged_legs']); before = rows(spec['previous_boundary_rows'])
    prior = rows(spec['previous_open_rows']); out = Path(spec['output'])
    actual = rows(out/'exit_observations.csv'); summary = read(out/'summary.json')
    publication = {sealed(out/n) for n in ['exit_observations.csv', 'summary.json']}
    assert len(publication) == 1; publication = publication.pop()
    assert registration != publication
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', registration, publication], cwd=ROOT).returncode == 0
    assert len(original) == len(before) == len(prior) == len(actual) == 860
    assert list(actual[0]) == list(original[0]) + spec['added_fields']
    key = lambda r: tuple(r[k] for k in ['signal_date', 'symbol', 'leg', 'exact_benchmark_date'])
    assert len({key(r) for r in original}) == 860
    primary, supplement = [{(r['symbol'], r['exact_date']): r for r in read(spec[k])['reviewed_dates']}
                           for k in ['primary_review', 'supplement_review']]
    inv = {(r['symbol'], r['exact_date']): r for r in rows(spec['merged_inventory'])}
    calendar = set(pd.read_csv(ROOT/spec['calendar'], usecols=['date'])['date'])
    date_cache, quote_cache, raw_cache, new_date_sources, new_quotes, new_raw_sources = {}, {}, {}, set(), set(), set()
    checked, reused_dates, reused_opens = [], 0, 0
    identity_columns = ['signal_date', 'symbol', 'leg', 'exact_benchmark_date']
    for old, previous, old_open, new in zip(original, before, prior, actual):
        assert {k:new[k] for k in old} == old
        assert all(old[k] == previous[k] == old_open[k] for k in identity_columns)
        for f in ['actual_exit_verified', 'limits_verified', 'trade_eligibility_verified',
            'opening_time_source_publication_verified', 'fills_created_by_exit_probe']:
            assert new[f] == 'False'
        if old['merged_required_execution_constraint'] != RETRY:
            assert new['exit_scope'] == 'OUTSIDE_DEFERRED_EXIT_SCOPE'
            assert all(new[f] == '' for f in spec['added_fields'] if f not in ['exit_scope',
                'actual_exit_verified', 'limits_verified', 'trade_eligibility_verified',
                'opening_time_source_publication_verified', 'fills_created_by_exit_probe'])
            continue
        checked.append(new); assert old['leg'] == 'exit'
        k = old['symbol'], old['exact_benchmark_date']; state = old['merged_primary_state']
        if state in ['PRIMARY_REVIEWED_BOUNDED_SUSPENSION', 'SUPPLEMENT_REVIEWED_BOUNDED_SUSPENSION']:
            is_supplement = state.startswith('SUPPLEMENT')
            rr = (supplement if is_supplement else primary)[k]; assert len(rr['claims']) == 1
            c = rr['claims'][0]; start, end, kind = c['start_date'], c['end_date'], c['end_kind']
            origin, claim_id = ('SUPPLEMENT' if is_supplement else 'PRIMARY'), c['claim_id']
            clock, session, precision = c.get('start_time_local') or '', c.get('start_session_local') or '', c.get('start_precision', '')
            if is_supplement:
                assert old['supplemental_open_suspension_proven'] == 'True' and old['supplemental_claim_ids'] == claim_id
        else:
            assert state in ['PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE', 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE']
            r = inv[k]; start = r['interval_start']; end = r['interval_resume_exclusive'] or r['bounded_confirmed_through']
            kind = 'RESUMPTION_EXCLUSIVE' if r['interval_resume_exclusive'] else 'CONFIRMED_THROUGH_INCLUSIVE'
            origin, claim_id, clock, session, precision = 'INHERITED_INVENTORY', '', '', '', ''
        assert new['exit_scope'] == 'AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY'
        assert all(new[f] == v for f, v in dict(exit_evidence_origin=origin, exit_claim_id=claim_id,
            exit_start_date=start, exit_bound_date=end, exit_bound_kind=kind,
            exit_start_time_local=clock, exit_start_session_local=session, exit_start_precision=precision).items())
        assert (not start or start <= k[1]) and (k[1] < end if kind == 'RESUMPTION_EXCLUSIVE' else k[1] <= end)
        source = spec['sources'][old['symbol']]; path = source['bars_file']
        assert path == str(Path(spec['bars_root'])/old['source_file']) and source['bars_sha256'] == old['source_sha256']
        if path not in date_cache:
            s = pd.read_parquet(ROOT/path, columns=['date'])['date'].dt.strftime('%Y-%m-%d')
            assert s.is_monotonic_increasing and not s.duplicated().any()
            date_cache[path] = s[s <= spec['snapshot_end']]
        dates = date_cache[path]; later = dates[dates > k[1]]
        first = later.min() if len(later) else ''
        formal = kind == 'RESUMPTION_EXCLUSIVE'
        relation = ('ONLY_DATED_SUSPENSION_CONFIRMATION_NO_FORMAL_RESUMPTION' if not formal else
            'NO_LATER_CACHED_DATE' if not first else 'FIRST_CACHED_DATE_BEFORE_ANNOUNCED_RESUMPTION' if first < end else
            'FIRST_CACHED_DATE_EQUALS_ANNOUNCED_RESUMPTION' if first == end else 'FIRST_CACHED_DATE_AFTER_ANNOUNCED_RESUMPTION')
        expected = dict(first_cached_date_after_target=first,
            cached_date_on_announced_resumption=str(bool((dates == end).any())) if formal else '',
            calendar_contains_announced_resumption=str(end in calendar) if formal else '',
            cached_dates_inside_confirmed_suspension=str(int((later < end).sum() if formal else (later <= end).sum())),
            boundary_cache_relation=relation)
        assert all(new[f] == value for f, value in expected.items())
        if previous['required_execution_constraint'] == RETRY:
            reused_dates += 1
            assert new['boundary_observation_method'] == 'REUSED_AUDITED_BATCH11'
            assert all(new[f] == previous[f] for f in spec['date_fact_fields'])
            assert (previous['suspension_start_date'], previous['evidence_bound_date'], previous['evidence_end_kind']) == (start, end, kind)
        else:
            new_date_sources.add(path); assert new['boundary_observation_method'] == 'NEW_CACHED_DATE_COLUMN_CHECK'
        if not formal or not (dates == end).any():
            assert new['opening_observation_method'] == ('ANNOUNCED_RESUMPTION_ROW_MISSING_NOT_PROBED' if formal else 'NO_FORMAL_RESUMPTION_NOT_PROBED')
            assert new['opening_observation_date'] == ''
            assert all(new[f] == '' for f in spec['observation_fields'])
            continue
        assert end <= spec['snapshot_end'] and new['opening_observation_date'] == end
        if old_open['opening_probe_scope'] == 'EXACT_ANNOUNCED_RESUMPTION_OPEN_OBSERVATION_ONLY':
            reused_opens += 1; assert old_open['opening_observation_date'] == end
            assert new['opening_observation_method'] == 'REUSED_AUDITED_BATCH11'
            assert all(new[f] == old_open[f] for f in spec['observation_fields'])
            continue
        assert new['opening_observation_method'] == 'NEW_EXACT_RESUMPTION_OPEN_OBSERVATION'
        new_quotes.add((old['symbol'], end)); new_raw_sources.add(old['symbol'])
        if path not in quote_cache:
            frame = pd.read_parquet(ROOT/path, columns=spec['parquet_columns']).set_index('date')
            assert not frame.index.duplicated().any(); quote_cache[path] = frame
        r = quote_cache[path].loc[pd.Timestamp(end)]
        if old['symbol'] not in raw_cache:
            raw_cache[old['symbol']] = json.loads(gzip.decompress((ROOT/source['raw_file']).read_bytes()))
        raw = raw_cache[old['symbol']]; names = raw['fields']
        assert raw['symbol'] == old['symbol'] and raw['source'] == source['price_source'] and len(names) == len(set(names))
        assert all(len(rr) == len(names) and rr[names.index('code')] == old['symbol'][:2]+'.'+old['symbol'][2:] for rr in raw['rows'])
        assert len({rr[names.index('date')] for rr in raw['rows']}) == len(raw['rows'])
        selected_raw = [rr for rr in raw['rows'] if rr[names.index('date')] == end]; assert len(selected_raw) == 1
        raw_record = dict(zip(names, selected_raw[0])); price = r['raw_open']
        positive = pd.notna(price) and np.isfinite(price) and price > 0
        if positive:
            assert float(raw_record['open']) == price
        status = ('NONPOSITIVE_OR_MISSING_RAW_OPEN' if not positive else
            'PROVIDER_SUSPENDED_OR_UNKNOWN' if pd.isna(r['is_suspended']) or bool(r['is_suspended']) else
            'POSITIVE_OPEN_PROVIDER_NOT_SUSPENDED_EXECUTION_UNVERIFIED')
        if pd.isna(price):
            assert new['raw_open_observed'] in ['', 'nan']
        else:
            assert float(new['raw_open_observed']) == price
        assert new['opening_observation_status'] == status
        for column, name in [('provider_is_suspended', 'is_suspended'), ('provider_is_st', 'is_st'),
            ('candidate_interval_observed', 'candidate_interval'), ('pit_eligibility_observed', 'pit_eligible')]:
            expected_value = '' if pd.isna(r[name]) else str(bool(r[name]))
            assert new[column] == expected_value
        previous_close = raw_record.get('preclose')
        expected_fields = dict(raw_archive_file=source['raw_file'], raw_archive_sha256=source['raw_sha256'],
            raw_preclose_field_present=str('preclose' in raw_record),
            raw_preclose_nonempty=str(previous_close is not None and str(previous_close).strip() != ''),
            raw_preclose_observed=cell(previous_close),
            explicit_limit_fields_available=str(all(f in pq.ParquetFile(ROOT/path).schema_arrow.names
                for f in ['limit_up', 'limit_down', 'limit_reference'])))
        assert all(new[f] == value for f, value in expected_fields.items())
    assert len(checked) == 232 and reused_dates == 170 and reused_opens == 81
    expected_summary = dict(status='PAPER_ONLY_BLOCKED', registration_commit=registration, original_legs_preserved=860,
        deferred_exit_legs=232, boundary_kind_counts=dict(Counter(r['exit_bound_kind'] for r in checked)),
        boundary_method_counts=dict(Counter(r['boundary_observation_method'] for r in checked)),
        opening_method_counts=dict(Counter(r['opening_observation_method'] for r in checked)),
        opening_status_counts=dict(Counter(r['opening_observation_status'] for r in checked if r['opening_observation_date'])),
        newly_read_date_sources=len(new_date_sources), newly_read_raw_sources=len(new_raw_sources),
        new_unique_opening_observations=len(new_quotes), reused_opening_observation_legs=81,
        reused_boundary_observation_legs=170, original_target_dates_replaced=False,
        old_source_values_or_model_parameters_changed=False, new_http_requests=0, new_market_requests=0,
        actual_exits_verified=0, new_fills=0, new_account_replays=0, qualified_win_rate=None,
        whole_history_net_metrics=None, output_sha256=sha(out/'exit_observations.csv'))
    assert summary == expected_summary
    assert all(line.startswith('A\t') for line in subprocess.check_output(
        ['git', 'diff', '--name-status', spec['preserve_base_commit']], cwd=ROOT, text=True).splitlines())
    assert sha('research/macos_sim_probe.swift') == spec['unrelated_swift_sha256']
    receipt = dict(status='PASS_DEFERRED_EXIT_OBSERVATIONS_ONLY_EXECUTION_UNVERIFIED',
        registration_commit=registration, publication_commit=publication, original_legs_preserved=860,
        independently_checked_deferred_exit_legs=232, prior_boundary_observations_reused=170,
        prior_opening_observations_reused=81, new_unique_opening_rows_checked=len(new_quotes),
        all_source_fingerprints_rechecked=len(spec['input_sha256']),
        independent_date_sources_read=len(date_cache), independent_new_quote_sources_read=len(quote_cache),
        new_test_count=tests['tests_run'], all_prior_tracked_files_preserved=True,
        new_http_requests=0, new_market_requests=0, actual_exits_verified=0,
        new_fills=0, new_account_replays=0, qualified_win_rate=None, whole_history_net_metrics=None,
        output_sha256={n:sha(out/n) for n in ['exit_observations.csv', 'summary.json']})
    with (ROOT/out/'verification.json').open('x') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    audit(sys.argv[1])
