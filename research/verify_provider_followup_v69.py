"""Independently reindex saved status rows; audit gaps, exact quotes and all old fields."""
from collections import Counter
from datetime import date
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


def read(p):
    return json.loads((ROOT/p).read_text())


def rows(p):
    with (ROOT/p).open() as f:
        return list(csv.DictReader(f))


def sha(p):
    return hashlib.sha256((ROOT/p).read_bytes()).hexdigest()


def sealed(p):
    c = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(p)], cwd=ROOT, text=True).strip()
    assert c and (ROOT/p).read_bytes() == subprocess.check_output(['git', 'show', c+':'+str(p)], cwd=ROOT)
    return c


def cell(v):
    return '' if v is None else str(v)


def audit(spec_path):
    registration = sealed(spec_path); spec = read(spec_path)
    for p, h in spec['input_sha256'].items():
        assert sha(p) == h, p
    for p, h in spec['implementation_sha256'].items():
        sealed(p); assert sha(p) == h
    tests = read(spec['test_receipt']); sealed(spec['test_receipt'])
    assert tests['status'] == 'PASS' and tests['exit_code'] == 0 and tests['tests_run'] == 12
    assert tests['spec_sha256'] == sha(spec_path) and tests['implementation_sha256'] == spec['implementation_sha256']
    previous_receipt = read(spec['previous_receipt']); sealed(spec['previous_receipt'])
    assert previous_receipt['status'] == 'PASS_DEFERRED_EXIT_OBSERVATIONS_ONLY_EXECUTION_UNVERIFIED'
    for name, h in previous_receipt['output_sha256'].items():
        assert sha(Path(spec['previous_receipt']).parent/name) == h
    original = rows(spec['previous_rows']); out = Path(spec['output'])
    actual, trace = rows(out/'provider_followup.csv'), rows(out/'status_scan.csv')
    summary = read(out/'summary.json')
    publication = {sealed(out/n) for n in ['provider_followup.csv', 'status_scan.csv', 'summary.json']}
    assert len(publication) == 1; publication = publication.pop()
    assert publication != registration
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', registration, publication], cwd=ROOT).returncode == 0
    assert len(original) == len(actual) == 860
    assert list(actual[0]) == list(original[0])+spec['added_fields']
    calendar = pd.read_csv(ROOT/spec['calendar'], usecols=['date'])['date']
    assert calendar.is_monotonic_increasing and not calendar.duplicated().any()
    calendar = calendar[calendar <= spec['snapshot_end']]
    sources, quotes, raw_prices, expected_trace, selected, candidates = {}, {}, {}, [], [], set()
    for index, (old, new) in enumerate(zip(original, actual)):
        assert {k:new[k] for k in old} == old
        for flag in ['official_resumption_verified_by_provider', 'first_executable_exit_verified',
                     'limits_verified_by_followup', 'fills_created_by_followup']:
            assert new[flag] == 'False'
        if old['opening_observation_method'] != 'NO_FORMAL_RESUMPTION_NOT_PROBED':
            assert new['followup_scope'] == 'OUTSIDE_REGISTERED_PROVIDER_SCAN'
            assert all(new[f] == '' for f in spec['added_fields'] if f not in [
                'followup_scope', 'official_resumption_verified_by_provider', 'first_executable_exit_verified',
                'limits_verified_by_followup', 'fills_created_by_followup'])
            continue
        selected.append(new)
        assert old['leg'] == 'exit' and old['exit_bound_kind'] == 'CONFIRMED_THROUGH_INCLUSIVE'
        assert new['followup_scope'] == 'PROVIDER_STATUS_AFTER_INCLUSIVE_BOUND_ONLY'
        symbol, bound = old['symbol'], old['exit_bound_date']; s = spec['sources'][symbol]
        assert s['bars_file'] == str(Path(spec['bars_root'])/old['source_file']) and s['bars_sha256'] == old['source_sha256']
        assert s['status_file'] == str(Path(s['bars_file']).with_name('status.json.gz'))
        if symbol not in sources:
            payload = json.loads(gzip.decompress((ROOT/s['status_file']).read_bytes()))
            assert payload['source'] == 'baostock_historical_status' and payload['symbol'] == symbol and payload['error_code'] == '0'
            names = payload['fields']; assert len(names) == len(set(names)) and {'date','code','tradestatus','isST'} <= set(names)
            assert all(len(r) == len(names) for r in payload['rows'])
            f = pd.DataFrame(payload['rows'], columns=names)
            assert f['code'].eq(symbol[:2]+'.'+symbol[2:]).all() and not f['date'].duplicated().any()
            assert f['date'].map(lambda d:date.fromisoformat(d).isoformat() == d).all()
            f['row_index'] = np.arange(len(f)); sources[symbol] = f.set_index('date')
        sequence = list(calendar[calendar > bound]); aligned = sources[symbol].reindex(sequence)
        traded = aligned.index[aligned['tradestatus'].eq('1')]
        first_trade = traded[0] if len(traded) else ''
        if first_trade:
            aligned = aligned.loc[:first_trade]; candidates.add((symbol, first_trade))
        events = []
        for day, r in aligned.iterrows():
            exists = pd.notna(r['row_index']); flag = r['tradestatus'] if exists else ''
            state = ('PROVIDER_REPORTED_TRADING' if flag == '1' else 'PROVIDER_REPORTED_NO_TRADE' if flag == '0' else
                'UNKNOWN_PROVIDER_TRADE_FLAG' if exists else 'PROVIDER_STATUS_ROW_ABSENT')
            event = dict(original_row_index=str(index), signal_date=old['signal_date'], symbol=symbol,
                original_target_date=old['exact_benchmark_date'], source_file=s['status_file'], scan_date=day,
                scan_state=state, provider_row_index=str(int(r['row_index'])) if exists else '',
                provider_tradestatus=flag, provider_is_st=r['isST'] if exists else '')
            events.append(event); expected_trace.append(event)
        unknown = [r for r in events if r['scan_state'] in ['PROVIDER_STATUS_ROW_ABSENT', 'UNKNOWN_PROVIDER_TRADE_FLAG']]
        state = (('PROVIDER_TRADE_SEEN_AFTER_UNKNOWN_STATUS_DATES' if unknown else
            'PROVIDER_TRADE_AFTER_EXPLICIT_NO_TRADE_OR_BOUND') if first_trade else
            'NO_LATER_BENCHMARK_SESSION' if not events else
            'NO_PROVIDER_TRADE_AND_STATUS_GAPS' if unknown else 'NO_PROVIDER_TRADE_BY_SNAPSHOT')
        facts = dict(followup_state=state, first_provider_trade_date=first_trade, scanned_sessions=str(len(events)),
            explicit_no_trade_sessions=str(sum(r['provider_tradestatus'] == '0' for r in events)),
            unknown_status_sessions=str(len(unknown)), first_unknown_status_date=unknown[0]['scan_date'] if unknown else '',
            last_scanned_session=events[-1]['scan_date'] if events else '',
            provider_followup_source=s['status_file'], provider_followup_sha256=s['status_sha256'])
        assert all(new[k] == v for k, v in facts.items())
        expected_quote_state = 'NO_PROVIDER_TRADE_OBSERVED'
        expected_open_values = None
        if first_trade:
            if symbol not in quotes:
                frame = pd.read_parquet(ROOT/s['bars_file'], columns=spec['parquet_columns']).set_index('date')
                assert not frame.index.duplicated().any(); quotes[symbol] = frame
            frame = quotes[symbol]; day = pd.Timestamp(first_trade)
            expected_quote_state = 'EXACT_QUOTE_ROW_MISSING'
            if day in frame.index:
                if symbol not in raw_prices:
                    p = json.loads(gzip.decompress((ROOT/s['raw_file']).read_bytes()))
                    assert p['symbol'] == symbol and p['source'] == s['price_source']
                    names = p['fields']; assert len(names) == len(set(names))
                    assert all(len(rr) == len(names) for rr in p['rows'])
                    rr = pd.DataFrame(p['rows'], columns=names)
                    assert rr['code'].eq(symbol[:2]+'.'+symbol[2:]).all() and not rr['date'].duplicated().any()
                    raw_prices[symbol] = rr.set_index('date')
                expected_quote_state = 'EXACT_ARCHIVED_PRICE_ROW_MISSING'
                if first_trade in raw_prices[symbol].index:
                    r = frame.loc[day]; raw = raw_prices[symbol].loc[first_trade]; price = r['raw_open']
                    positive = pd.notna(price) and np.isfinite(price) and price > 0
                    if positive:
                        assert float(raw['open']) == price
                    observation_state = ('NONPOSITIVE_OR_MISSING_RAW_OPEN' if not positive else
                        'PROVIDER_SUSPENDED_OR_UNKNOWN' if pd.isna(r['is_suspended']) or bool(r['is_suspended']) else
                        'POSITIVE_OPEN_PROVIDER_NOT_SUSPENDED_EXECUTION_UNVERIFIED')
                    for field, column in [('provider_is_suspended', 'is_suspended'), ('provider_is_st', 'is_st'),
                        ('candidate_interval_observed','candidate_interval'), ('pit_eligibility_observed','pit_eligible')]:
                        assert new['followup_'+field] == ('' if pd.isna(r[column]) else str(bool(r[column])))
                    if pd.isna(price):
                        assert new['followup_raw_open_observed'] in ['', 'nan']
                    else:
                        assert float(new['followup_raw_open_observed']) == price
                    pc = raw.get('preclose'); columns = pq.ParquetFile(ROOT/s['bars_file']).schema_arrow.names
                    expected_open_values = dict(raw_archive_file=s['raw_file'], raw_archive_sha256=s['raw_sha256'],
                        raw_preclose_field_present=str('preclose' in raw.index),
                        raw_preclose_nonempty=str(pc is not None and str(pc).strip() != ''),
                        raw_preclose_observed=cell(pc), explicit_limit_fields_available=str(
                            all(k in columns for k in ['limit_up', 'limit_down', 'limit_reference'])),
                        opening_observation_status=observation_state)
                    status_st = sources[symbol].loc[first_trade, 'isST']
                    normal_st = None if pd.isna(r['is_st']) else bool(r['is_st'])
                    expected_st = False if status_st == '0' else True if status_st == '1' else None
                    expected_quote_state = ('EXACT_PROVIDER_TRADE_QUOTE_ROW_EXECUTION_UNVERIFIED' if
                        pd.notna(r['is_suspended']) and not bool(r['is_suspended']) and normal_st is expected_st else
                        'NORMALIZED_PROVIDER_STATUS_CONFLICT')
        assert new['followup_quote_status'] == expected_quote_state
        if expected_open_values is None:
            assert all(new['followup_'+f] == '' for f in spec['observation_fields'])
        else:
            assert all(new['followup_'+k] == v for k, v in expected_open_values.items())
    assert len(selected) == 114 and trace == expected_trace
    expected_summary = dict(status='PAPER_ONLY_BLOCKED', registration_commit=registration, original_legs_preserved=860,
        provider_followup_legs=114, status_sources_read=len(sources), archived_price_sources_read=len(raw_prices),
        scanned_session_rows=len(trace), unique_candidate_quote_dates=len(candidates),
        followup_state_counts=dict(Counter(r['followup_state'] for r in selected)),
        followup_quote_status_counts=dict(Counter(r['followup_quote_status'] for r in selected)),
        quote_observation_state_counts=dict(Counter(r['followup_opening_observation_status'] for r in selected if r['followup_raw_archive_file'])),
        original_target_dates_replaced=False, official_primary_states_changed=False, model_or_selection_changed=False,
        new_http_requests=0, new_market_requests=0, new_fills=0, new_account_replays=0,
        qualified_win_rate=None, whole_history_net_metrics=None,
        output_sha256={n:sha(out/n) for n in ['provider_followup.csv', 'status_scan.csv']})
    assert summary == expected_summary
    assert all(line.startswith('A\t') for line in subprocess.check_output(
        ['git','diff','--name-status',spec['preserve_base_commit']],cwd=ROOT,text=True).splitlines())
    assert sha('research/macos_sim_probe.swift') == spec['unrelated_swift_sha256']
    receipt = dict(status='PASS_PROVIDER_FOLLOWUP_ONLY_NO_OFFICIAL_RESUMPTION_OR_EXECUTION',
        registration_commit=registration, publication_commit=publication, original_rows_and_columns_preserved=860,
        independently_scanned_legs=114, independent_status_sources_read=len(sources),
        independently_checked_scan_rows=len(trace), unique_candidate_quote_dates_checked=len(candidates),
        independent_quote_sources_read=len(quotes), independent_archived_price_sources_read=len(raw_prices),
        input_fingerprints_checked=len(spec['input_sha256']), new_tests_passed=12, old_tests_rerun=0,
        primary_states_unchanged=True, all_prior_tracked_files_preserved=True, new_http_requests=0,
        new_market_requests=0, new_fills=0, new_account_replays=0, qualified_win_rate=None, whole_history_net_metrics=None,
        output_sha256={n:sha(out/n) for n in ['provider_followup.csv','status_scan.csv','summary.json']})
    with (ROOT/out/'verification.json').open('x') as f:
        json.dump(receipt,f,ensure_ascii=False,indent=2); f.write('\n')
    print(json.dumps(receipt,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    audit(sys.argv[1])
