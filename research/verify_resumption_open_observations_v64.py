"""Audit exact-date opening observations without importing their producer."""
from collections import Counter
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path
import subprocess

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v64_resumption_open_observations.json'
IMPL = 'research/asr_v64_resumption_open_observations.py'
SELF = 'research/verify_resumption_open_observations_v64.py'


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


def display(value):
    return '' if value is None or value is pd.NA else str(value)


def verify():
    registration = sealed(SPEC); assert sealed(IMPL) == registration
    verifier_commit = sealed(SELF); spec = read(SPEC); out = spec['output']
    commits = [sealed(out+'/'+name) for name in ['opening_observations.csv', 'summary.json']]
    assert commits[0] == commits[1] == verifier_commit and commits[0] != registration
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', registration, commits[0]], cwd=ROOT).returncode == 0
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    base = read(spec['base_verification'])
    assert sealed(spec['base_verification']).startswith(spec['base_verification_commit'])
    assert base['status'] == 'PASS_BOUNDARY_CACHE_DATES_ONLY_NO_EXECUTION_OR_SETTLEMENT_PROOF'
    assert base['output_sha256']['boundary_cache.csv'] == sha(spec['base_rows'])
    assert sealed(spec['base_rows']) == base['publication_commit']
    original = rows(spec['base_rows']); actual = rows(out+'/opening_observations.csv'); summary = read(out+'/summary.json')
    assert len(original) == len(actual) == spec['expected_original_legs'] == 860
    assert summary['registration_commit'] == registration and summary['input_sha256'] == spec['input_sha256']
    assert summary['output_sha256'] == sha(out+'/opening_observations.csv')
    targets = [r for r in original if r['evidence_end_kind'] == 'RESUMPTION_EXCLUSIVE']
    assert len(targets) == spec['expected_probe_legs'] == 81
    symbol_dates = {symbol: sorted({r['announced_resumption_date'] for r in targets if r['symbol'] == symbol})
                    for symbol in {r['symbol'] for r in targets}}
    assert set(symbol_dates) == set(spec['sources'])
    schema = read('data_research/asr_v64/exit_opening_probe_schema_preparation.json')['sources']
    frames, archives, archive_columns = {}, {}, {}
    for symbol, selected_dates in symbol_dates.items():
        source = spec['sources'][symbol]
        assert spec['input_sha256'][source['bars_file']] == source['bars_sha256']
        assert spec['input_sha256'][source['raw_file']] == source['raw_sha256']
        frame = pd.read_parquet(ROOT/source['bars_file'], columns=spec['parquet_columns'],
                                filters=[('date', 'in', [pd.Timestamp(d).to_pydatetime() for d in selected_dates])])
        assert frame.date.notna().all() and not frame.date.duplicated().any()
        assert sorted(frame.date.dt.strftime('%Y-%m-%d').tolist()) == selected_dates
        frames[symbol] = frame.set_index('date')
        with gzip.open(ROOT/source['raw_file'], 'rt') as handle:
            raw = json.load(handle)
        assert raw['symbol'] == symbol and raw['source'] == source['price_source']
        assert len(set(raw['fields'])) == len(raw['fields'])
        archive = pd.DataFrame(raw['rows'], columns=raw['fields'])
        chosen = archive[archive.date.isin(selected_dates)]
        assert len(chosen) == len(selected_dates) and chosen.date.is_unique
        assert chosen.code.eq(symbol[:2]+'.'+symbol[2:]).all()
        archives[symbol] = chosen.set_index('date'); archive_columns[symbol] = set(raw['fields'])
    fields = dict(opening_probe_scope='', opening_observation_date='', raw_open_observed='',
                  provider_is_suspended='', provider_is_st='', candidate_interval_observed='',
                  pit_eligibility_observed='', raw_archive_file='', raw_archive_sha256='',
                  raw_preclose_field_present='', raw_preclose_nonempty='', raw_preclose_observed='',
                  explicit_limit_fields_available='', opening_observation_status='',
                  limits_verified='False', trade_eligibility_verified='False',
                  opening_time_source_publication_verified='False', fills_created_by_open_probe='False')
    statuses = Counter(); st = Counter(); pit = Counter(); quote_keys = set()
    present_count = nonempty_count = explicit_count = checked = without_resumption = outside = 0
    for old, new in zip(original, actual):
        assert set(new) == set(old) | set(fields) and all(new[k] == value for k, value in old.items())
        expected = dict(old, **fields)
        if old['evidence_end_kind'] == 'RESUMPTION_EXCLUSIVE':
            checked += 1; symbol, day = old['symbol'], old['announced_resumption_date']
            source = spec['sources'][symbol]; row = frames[symbol].loc[pd.Timestamp(day)]
            price = row['raw_open']; suspended = row['is_suspended']
            valid_open = pd.notna(price) and math.isfinite(float(price)) and float(price) > 0
            not_suspended = pd.notna(suspended) and suspended == False
            status = ('NONPOSITIVE_OR_MISSING_RAW_OPEN' if not valid_open else
                      'POSITIVE_OPEN_PROVIDER_NOT_SUSPENDED_EXECUTION_UNVERIFIED' if not_suspended else
                      'PROVIDER_SUSPENDED_OR_UNKNOWN')
            has_field = 'preclose' in archive_columns[symbol]
            preclose = archives[symbol].loc[day, 'preclose'] if has_field else None
            nonempty = preclose is not None and str(preclose).strip() != ''
            explicit = {'limit_up', 'limit_down', 'limit_reference'} <= set(schema[source['bars_file']]['fields'])
            expected.update(opening_probe_scope='EXACT_ANNOUNCED_RESUMPTION_OPEN_OBSERVATION_ONLY',
                            opening_observation_date=day, raw_open_observed=display(price),
                            provider_is_suspended=display(suspended), provider_is_st=display(row['is_st']),
                            candidate_interval_observed=display(row['candidate_interval']),
                            pit_eligibility_observed=display(row['pit_eligible']),
                            raw_archive_file=source['raw_file'], raw_archive_sha256=source['raw_sha256'],
                            raw_preclose_field_present=str(has_field), raw_preclose_nonempty=str(nonempty),
                            raw_preclose_observed=display(preclose), explicit_limit_fields_available=str(explicit),
                            opening_observation_status=status)
            statuses[status] += 1; st[str(row['is_st'])] += 1; pit[str(row['pit_eligible'])] += 1
            present_count += has_field; nonempty_count += nonempty; explicit_count += explicit
            quote_keys.add((symbol, day))
        elif old['evidence_end_kind'] == 'CONFIRMED_THROUGH_INCLUSIVE':
            without_resumption += 1
            expected['opening_probe_scope'] = 'DEFERRED_EXIT_NO_FORMAL_RESUMPTION_NOT_PROBED'
        else:
            outside += 1; expected['opening_probe_scope'] = 'OUTSIDE_AUDITED_DEFERRED_EXIT_SCOPE'
        assert new == expected, (old['symbol'], old['exact_benchmark_date'])
    assert checked == summary['probed_legs'] == 81 and without_resumption == 89 and outside == 690
    assert len(quote_keys) == summary['unique_opening_observation_rows'] == summary['new_cached_open_observations']
    assert len(frames) == summary['unique_parquet_sources']
    assert summary['opening_observation_status_counts'] == dict(statuses)
    assert summary['provider_st_counts'] == dict(st) and summary['pit_eligibility_counts'] == dict(pit)
    assert summary['raw_preclose_field_present_legs'] == present_count
    assert summary['raw_preclose_nonempty_legs'] == nonempty_count
    assert summary['explicit_limit_fields_available_legs'] == explicit_count
    assert summary['parquet_columns_read'] == spec['parquet_columns']
    for key in ['actual_exits_verified', 'new_fills', 'new_account_replays', 'new_http_requests', 'market_data_downloads']:
        assert summary[key] == 0
    for key in ['source_values_changed', 'strategy_parameters_changed', 'today_close_high_low_volume_or_amount_used_to_decide_fill']:
        assert summary[key] is False
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert sha('research/macos_sim_probe.swift') == 'e8e18b8080fee29c765e746fed4707d086ecb5498e781940ee12025e1ebcba6b'
    changes = subprocess.check_output(['git', 'diff', '--name-status',
                                     'ab5429b6678a50c6f9c933a37ec97bc33d2bfa42'], cwd=ROOT, text=True).splitlines()
    assert all(line.startswith('A\t') for line in changes)
    receipt = dict(status='PASS_EXACT_OPEN_OBSERVATIONS_ONLY_EXECUTION_UNVERIFIED', registration_commit=registration,
                   publication_commit=commits[0], verifier_commit=verifier_commit, verifier_sha256=sha(SELF),
                   original_legs_preserved=860, independently_probed_legs=checked,
                   independently_checked_unique_quote_rows=len(quote_keys), parquet_and_raw_sources_checked=len(frames),
                   preserved_no_formal_resumption_legs=without_resumption, preserved_outside_scope_legs=outside,
                   opening_status_counts=dict(statuses), provider_st_counts=dict(st), pit_eligibility_counts=dict(pit),
                   raw_preclose_field_present_legs=present_count, raw_preclose_nonempty_legs=nonempty_count,
                   explicit_limit_fields_available_legs=explicit_count,
                   method='Independent pandas exact-date indexing and archived provider rows;no producer imported.',
                   all_prior_tracked_files_preserved=True,
                   output_sha256={name:sha(out+'/'+name) for name in ['opening_observations.csv', 'summary.json']},
                   actual_exits_verified=0, new_fills=0, new_account_replays=0, new_http_requests=0,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    with (ROOT/out/'verification.json').open('x') as handle:
        json.dump(receipt, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    verify()
