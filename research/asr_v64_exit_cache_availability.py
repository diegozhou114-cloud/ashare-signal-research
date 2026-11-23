"""Inventory cached later row dates only; never infer tradability or create fills."""
from bisect import bisect_right
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v64_exit_cache_availability.json'
SOURCE = 'research/asr_v64_exit_cache_availability.py'
RETRY = 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'


def digest(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def run():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    assert commit, 'Seal the protocol and implementation before reading dates'
    for path in (SPEC, SOURCE):
        assert (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    spec = read(SPEC)
    for path, expected in spec['input_sha256'].items():
        assert digest(path) == expected, path
    receipt = read(spec['base_verification'])
    assert receipt['status'] == 'PASS' and receipt['reviewed_dates'] == 200
    assert receipt['original_legs_preserved'] == 860
    with (ROOT/spec['base_legs']).open() as f:
        original = list(csv.DictReader(f))
    manifest = read(spec['bars_manifest'])
    sources = {r['symbol']: r['bars'] for r in manifest['results'] if r['ok']}
    dates, rows = {}, []
    for leg in original:
        row = dict(leg, cache_availability='OUTSIDE_FROZEN_DEFERRED_EXIT_SCOPE',
                   first_cached_later_date='', last_cached_later_date='', cached_later_rows='',
                   actual_exit_verified=False, fills_created_by_inventory=False)
        if leg['required_execution_constraint'] == RETRY:
            assert leg['leg'] == 'exit'
            source = sources[leg['symbol']]
            assert (source['file'], source['sha256']) == (leg['source_file'], leg['source_sha256'])
            path = str(Path(spec['bars_root'])/source['file'])
            assert path in spec['input_sha256'], 'Unregistered source'
            if path not in dates:
                values = pq.read_table(ROOT/path, columns=['date']).column('date').to_pylist()
                days = [v.date().isoformat() for v in values]
                assert days == sorted(set(days)), 'Duplicate or unordered cached dates'
                dates[path] = [d for d in days if d <= spec['snapshot_end']]
            days = dates[path]
            later = days[bisect_right(days, leg['exact_benchmark_date']):]
            row.update(cache_availability='CACHED_LATER_ROWS_TRADABILITY_UNVERIFIED' if later else
                       'NO_LATER_CACHED_ROW_WITHIN_SNAPSHOT',
                       first_cached_later_date=later[0] if later else '',
                       last_cached_later_date=later[-1] if later else '', cached_later_rows=len(later))
        rows.append(row)
    counts = Counter(r['cache_availability'] for r in rows)
    assert len(rows) == spec['expected_original_legs'] == 860
    assert sum(r['required_execution_constraint'] == RETRY for r in rows) == spec['expected_deferred_exits'] == 157
    out = ROOT/spec['output']; out.mkdir(parents=True, exist_ok=False)
    path = out/'availability.csv'
    with path.open('x', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader(); writer.writerows(rows)
    summary = dict(status='CACHE_DATE_PREPARATION_ONLY_EXITS_UNVERIFIED', registration_commit=commit,
                   base_reviewed_dates=200, original_legs_preserved=len(rows), deferred_exit_legs=157,
                   unique_source_files_checked=len(dates), availability_counts=dict(counts),
                   input_sha256=spec['input_sha256'], output_sha256=digest(path.relative_to(ROOT)),
                   read_parquet_columns=['date'], new_price_observations=0, new_fills=0, new_account_replays=0,
                   new_http_requests=0, original_target_dates_replaced=False, signal_features_changed=False,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    with (out/'summary.json').open('x') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps({k:v for k,v in summary.items() if k != 'input_sha256'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
