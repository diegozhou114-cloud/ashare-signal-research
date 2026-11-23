"""Offline verification of retained live primary and controlled-backup receipts."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_forward_v53 import feature_row


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def verify(e2e_protocol, canonical_protocol):
    spec, canonical_spec = read(e2e_protocol), read(canonical_protocol)
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    result = read(public / 'summary.json')
    assert result['spec_sha256'] == sha(ROOT / e2e_protocol)
    assert subprocess.check_output(['git', 'show', result['registration_commit'] + ':' + e2e_protocol], cwd=ROOT) == (ROOT / e2e_protocol).read_bytes()
    for path, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / path) == digest, path
    for path, digest in result['raw_files_sha256'].items():
        assert sha(directory / path) == digest, path
    canonical_public = ROOT / canonical_spec['report_directory']
    canonical_summary = read(canonical_public / 'summary.json')
    canonical_audit = read(canonical_public / 'source_and_model_audit.json')
    assert canonical_audit['status'] == 'PASS_TRAINING_CONVENTION_SOURCE_AND_THREE_MODEL_PARITY'
    assert canonical_audit['summary_sha256'] == sha(canonical_public / 'summary.json')
    reference = next(r for r in canonical_summary['records'] if r['symbol'] == spec['symbol'])
    assert sha(ROOT / reference['bars']) == reference['bars_sha256']
    reference_bars = pd.read_parquet(ROOT / reference['bars'])
    columns = ['raw_open', 'raw_close', 'raw_high', 'raw_low', 'open', 'close', 'high', 'low', 'adjust_factor']
    counts, frames = {}, []
    expected = [('default_primary', 'akshare_eastmoney', 2), ('controlled_primary_unavailable', 'akshare_sina', 5)]
    assert len(result['results']) == len(expected)
    for record, (mode, provider, requests) in zip(result['results'], expected):
        assert record['ok'] and record['probe_mode'] == mode and record['raw_provider'] == provider
        assert record['factor_origin'] == 'REGISTERED_SAME_DATE_CACHE'
        assert record['factor_provider'] == 'akshare_sina'
        route = read(directory / mode / 'vendor' / spec['symbol'] / 'route.json')
        assert route['selected_provider'] == provider and route['whole_pair_from_one_provider']
        if mode == 'controlled_primary_unavailable':
            assert route['attempts'][0]['skipped']
            assert route['attempts'][0]['reason'] == 'CONTROLLED_PROBE_PRIMARY_UNAVAILABLE_NOT_A_REAL_TIMEOUT'
        paths = list((directory / mode).glob('vendor/*/*/http/*/request.json'))
        assert len(paths) == requests
        for path in paths:
            receipt = read(path.with_name('receipt.json'))
            assert receipt['ok'] and receipt['http_status'] == 200
            assert receipt['retries'] == receipt['redirects_followed'] == 0
            assert sha(path.with_name('response.bin')) == receipt['response_sha256']
        assert sha(record['bars']) == record['bars_sha256']
        bars = pd.read_parquet(record['bars'])
        assert bars.date.tolist() == reference_bars.date.tolist()
        np.testing.assert_array_equal(bars[columns], reference_bars[columns])
        counts[mode] = requests
        frames.append(bars)
    left, right = frames
    a, ar = feature_row(left, spec['end'])
    b, br = feature_row(right, spec['end'])
    assert ar is br is None and len(a.columns) == len(b.columns) == 66
    comparison = dict(canonical_ohlc_exact=True, rows=len(left),
                      max_amount_relative_diff=float(((left.amount-right.amount).abs()/left.amount).max()),
                      max_volume_abs_diff_hands=float((left.volume-right.volume).abs().max()),
                      max_abs_float32_feature_difference=float(np.nanmax(np.abs(a.to_numpy()-b.to_numpy()))))
    assert comparison == result['comparison']
    assert sum(counts.values()) == result['actual_new_http_requests'] == 7
    assert result['all_paths_passed'] and result['controlled_primary_unavailability']
    assert not result['real_primary_network_timeout_observed'] and not result['future_returns_tested']
    assert result['qualified_win_rate'] is None
    output = dict(status='PASS_LIVE_PRIMARY_AND_CONTROLLED_BACKUP_EVIDENCE',
                  verified_at=datetime.now(timezone.utc).isoformat(), verifier_sha256=sha(Path(__file__)),
                  summary_sha256=sha(public / 'summary.json'), canonical_audit_sha256=sha(canonical_public / 'source_and_model_audit.json'),
                  verified_http_requests=counts, comparison=comparison, new_http_requests=0,
                  real_primary_network_timeout_observed=False, qualified_win_rate=None)
    with (public / 'entrypoint_audit.json').open('x') as stream:
        json.dump(output, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    verify(*sys.argv[1:])
