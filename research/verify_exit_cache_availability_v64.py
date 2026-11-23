"""Reconstruct the date-only inventory independently with pandas boolean masks."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v64_exit_cache_availability.json'
IMPL = 'research/asr_v64_exit_cache_availability.py'
SELF = 'research/verify_exit_cache_availability_v64.py'


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def rows(path):
    with (ROOT/path).open() as f:
        return list(csv.DictReader(f))


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    assert commit and (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    return commit


def verify():
    registration_commit = sealed(SPEC); sealed(IMPL); sealed(SELF)
    spec = read(SPEC); out = spec['output']
    commits = [sealed(out+'/'+name) for name in ['availability.csv', 'summary.json']]
    assert len(set(commits)) == 1 and commits[0] != registration_commit
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', registration_commit, commits[0]], cwd=ROOT).returncode == 0
    for path, expected in spec['input_sha256'].items():
        assert sha(path) == expected, path
    summary = read(out+'/summary.json'); original = rows(spec['base_legs']); actual = rows(out+'/availability.csv')
    assert summary['registration_commit'] == registration_commit
    assert sha(out+'/availability.csv') == summary['output_sha256']
    assert summary['input_sha256'] == spec['input_sha256']
    assert len(original) == len(actual) == spec['expected_original_legs'] == 860
    assert summary['read_parquet_columns'] == ['date']
    extra = {'cache_availability', 'first_cached_later_date', 'last_cached_later_date', 'cached_later_rows',
             'actual_exit_verified', 'fills_created_by_inventory'}
    cache = {}; counts = Counter(); checked = 0
    for old, new in zip(original, actual):
        assert set(new) == set(old) | extra and all(new[k] == v for k,v in old.items())
        assert new['actual_exit_verified'] == new['fills_created_by_inventory'] == 'False'
        if old['required_execution_constraint'] != 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION':
            assert new['cache_availability'] == 'OUTSIDE_FROZEN_DEFERRED_EXIT_SCOPE'
            assert all(new[k] == '' for k in ['first_cached_later_date', 'last_cached_later_date', 'cached_later_rows'])
        else:
            assert old['leg'] == 'exit'; checked += 1
            path = str(Path(spec['bars_root'])/old['source_file'])
            assert spec['input_sha256'][path] == old['source_sha256']
            if path not in cache:
                frame = pd.read_parquet(ROOT/path, columns=['date'])
                assert frame.date.notna().all() and not frame.date.duplicated().any()
                cache[path] = frame.date
            dates = cache[path]
            later = dates[(dates > pd.Timestamp(old['exact_benchmark_date'])) & (dates <= pd.Timestamp(spec['snapshot_end']))]
            expected = 'CACHED_LATER_ROWS_TRADABILITY_UNVERIFIED' if len(later) else 'NO_LATER_CACHED_ROW_WITHIN_SNAPSHOT'
            assert new['cache_availability'] == expected and int(new['cached_later_rows']) == len(later)
            assert new['first_cached_later_date'] == (later.min().date().isoformat() if len(later) else '')
            assert new['last_cached_later_date'] == (later.max().date().isoformat() if len(later) else '')
        counts[new['cache_availability']] += 1
    assert checked == spec['expected_deferred_exits'] == summary['deferred_exit_legs'] == 157
    assert dict(counts) == summary['availability_counts'] and len(cache) == summary['unique_source_files_checked']
    for key in ['new_price_observations', 'new_fills', 'new_account_replays', 'new_http_requests']:
        assert summary[key] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert summary['original_target_dates_replaced'] is summary['signal_features_changed'] is False
    receipt = dict(status='PASS_CACHE_DATE_INVENTORY_ONLY_NO_EXECUTION_PROOF', registration_commit=registration_commit,
                   publication_commit=commits[0], verifier_commit=sealed(SELF), verifier_sha256=sha(SELF),
                   original_legs_preserved=860, independently_checked_deferred_exit_legs=checked,
                   independently_read_source_files=len(cache), availability_counts=dict(counts),
                   method='Independent pandas boolean date masks and min/max/count; no inventory implementation imported.',
                   output_sha256={name:sha(out+'/'+name) for name in ['availability.csv', 'summary.json']},
                   new_price_observations=0, new_fills=0, new_account_replays=0, new_http_requests=0,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    with (ROOT/out/'verification.json').open('x') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    verify()
