"""Observe exact announced-resumption opens without certifying any executable exit."""
from collections import Counter, defaultdict
from datetime import datetime
import csv
import gzip
import hashlib
import json
import math
from pathlib import Path
import subprocess

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v64_resumption_open_observations.json'
SOURCE = 'research/asr_v64_resumption_open_observations.py'


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def run():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    assert commit, 'Seal protocol and implementation before observing prices or status values'
    for path in [SPEC, SOURCE]:
        assert (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    spec = read(SPEC)
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    verified = read(spec['base_verification'])
    assert verified['status'] == 'PASS_BOUNDARY_CACHE_DATES_ONLY_NO_EXECUTION_OR_SETTLEMENT_PROOF'
    with (ROOT/spec['base_rows']).open() as handle:
        original = list(csv.DictReader(handle))
    targets = [r for r in original if r['evidence_end_kind'] == 'RESUMPTION_EXCLUSIVE']
    assert len(original) == 860 and len(targets) == spec['expected_probe_legs'] == 81
    days = defaultdict(set)
    for row in targets:
        assert row['boundary_cache_relation'] == 'FIRST_CACHED_DATE_EQUALS_ANNOUNCED_RESUMPTION'
        days[row['symbol']].add(row['announced_resumption_date'])
    observations, raw_rows, schemas = {}, {}, {}
    sources = spec['sources']
    assert set(days) == set(sources)
    for symbol, selected_days in days.items():
        source = sources[symbol]
        schema = pq.ParquetFile(ROOT/source['bars_file']).schema_arrow
        schemas[symbol] = set(schema.names)
        table = pq.read_table(ROOT/source['bars_file'], columns=spec['parquet_columns'],
                              filters=[('date', 'in', [datetime.fromisoformat(d) for d in sorted(selected_days)])])
        records = table.to_pylist()
        assert len(records) == len(selected_days)
        for record in records:
            key = symbol, record['date'].date().isoformat()
            assert key not in observations
            observations[key] = record
        raw = json.loads(gzip.decompress((ROOT/source['raw_file']).read_bytes()))
        assert raw['symbol'] == symbol and len(set(raw['fields'])) == len(raw['fields'])
        assert raw['source'] == source['price_source']
        names = raw['fields']; date_index, code_index = names.index('date'), names.index('code')
        assert all(len(r) == len(names) for r in raw['rows'])
        for record in raw['rows']:
            if record[date_index] in selected_days:
                assert record[code_index] == symbol[:2]+'.'+symbol[2:]
                key = symbol, record[date_index]; assert key not in raw_rows
                raw_rows[key] = dict(zip(names, record))
        assert all((symbol, d) in raw_rows for d in selected_days)
    output = []
    for old in original:
        scope = ('DEFERRED_EXIT_NO_FORMAL_RESUMPTION_NOT_PROBED' if old['evidence_end_kind'] ==
                 'CONFIRMED_THROUGH_INCLUSIVE' else 'OUTSIDE_AUDITED_DEFERRED_EXIT_SCOPE')
        row = dict(old, opening_probe_scope=scope, opening_observation_date='', raw_open_observed='',
                   provider_is_suspended='', provider_is_st='', candidate_interval_observed='',
                   pit_eligibility_observed='', raw_archive_file='', raw_archive_sha256='',
                   raw_preclose_field_present='', raw_preclose_nonempty='', raw_preclose_observed='',
                   explicit_limit_fields_available='', opening_observation_status='',
                   limits_verified=False, trade_eligibility_verified=False,
                   opening_time_source_publication_verified=False, fills_created_by_open_probe=False)
        if old['evidence_end_kind'] == 'RESUMPTION_EXCLUSIVE':
            symbol, day = old['symbol'], old['announced_resumption_date']; source = sources[symbol]
            current, raw = observations[symbol, day], raw_rows[symbol, day]
            price = current['raw_open']
            positive = price is not None and math.isfinite(price) and price > 0
            status = ('NONPOSITIVE_OR_MISSING_RAW_OPEN' if not positive else
                      'PROVIDER_SUSPENDED_OR_UNKNOWN' if current['is_suspended'] is not False else
                      'POSITIVE_OPEN_PROVIDER_NOT_SUSPENDED_EXECUTION_UNVERIFIED')
            preclose = raw.get('preclose')
            row.update(opening_probe_scope='EXACT_ANNOUNCED_RESUMPTION_OPEN_OBSERVATION_ONLY',
                       opening_observation_date=day, raw_open_observed=price,
                       provider_is_suspended=current['is_suspended'], provider_is_st=current['is_st'],
                       candidate_interval_observed=current['candidate_interval'],
                       pit_eligibility_observed=current['pit_eligible'],
                       raw_archive_file=source['raw_file'], raw_archive_sha256=source['raw_sha256'],
                       raw_preclose_field_present='preclose' in raw,
                       raw_preclose_nonempty=preclose is not None and str(preclose).strip() != '',
                       raw_preclose_observed=preclose,
                       explicit_limit_fields_available=all(k in schemas[symbol] for k in
                                                          ['limit_up', 'limit_down', 'limit_reference']),
                       opening_observation_status=status)
        output.append(row)
    selected = [r for r in output if r['opening_probe_scope'] == 'EXACT_ANNOUNCED_RESUMPTION_OPEN_OBSERVATION_ONLY']
    out = ROOT/spec['output']; out.mkdir(parents=True, exist_ok=False)
    target = out/'opening_observations.csv'
    with target.open('x', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(output[0]), lineterminator='\n')
        writer.writeheader(); writer.writerows(output)
    summary = dict(status='EXACT_OPEN_OBSERVATIONS_ONLY_LIMITS_PIT_AND_SETTLEMENT_UNVERIFIED',
                   registration_commit=commit, original_legs_preserved=len(output), probed_legs=len(selected),
                   unique_opening_observation_rows=len(observations), unique_parquet_sources=len(days),
                   opening_observation_status_counts=dict(Counter(r['opening_observation_status'] for r in selected)),
                   provider_st_counts=dict(Counter(str(r['provider_is_st']) for r in selected)),
                   pit_eligibility_counts=dict(Counter(str(r['pit_eligibility_observed']) for r in selected)),
                   raw_preclose_field_present_legs=sum(r['raw_preclose_field_present'] for r in selected),
                   raw_preclose_nonempty_legs=sum(r['raw_preclose_nonempty'] for r in selected),
                   explicit_limit_fields_available_legs=sum(r['explicit_limit_fields_available'] for r in selected),
                   parquet_columns_read=spec['parquet_columns'], input_sha256=spec['input_sha256'],
                   output_sha256=sha(target.relative_to(ROOT)), new_cached_open_observations=len(observations),
                   market_data_downloads=0, source_values_changed=False, strategy_parameters_changed=False,
                   today_close_high_low_volume_or_amount_used_to_decide_fill=False,
                   actual_exits_verified=0, new_fills=0, new_account_replays=0, new_http_requests=0,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    with (out/'summary.json').open('x') as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps({k:v for k,v in summary.items() if k != 'input_sha256'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
