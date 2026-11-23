"""Rebuild retrospective quote inputs from the recorded provider responses."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse

import joblib
import pandas as pd

import asr_four_model_forward_v86 as forward
import asr_recover_market_history as recovery
import asr_signal_audit_v146 as audit
from asr_eastmoney_pairs_v78 import sha, utcnow, write_json

ROOT = recovery.ROOT


def check_record(record, original, root, evidence):
    symbol, end, start = record['symbol'], original['day'], original['history_start']
    table = audit.path(record['bars'])
    directory = table.parents[3]
    canonical = directory / 'live' / 'canonical' / symbol
    assert table == canonical / 'bars.parquet'
    assert recovery.verify_bar(directory, symbol, record, original)
    vendor = directory / 'live' / 'vendor' / symbol
    route = audit.read(audit.add(evidence, vendor / 'route.json'))
    assert route['symbol'] == symbol and route['start'] == start and route['end'] == end
    assert route['whole_pair_from_one_provider'] and route['ok']
    attempt, = [a for a in route['attempts'] if a.get('accepted')]
    provider = attempt['provider']
    assert provider == route['selected_provider'] == record['raw_provider']
    selected = audit.read(audit.add(evidence, vendor / provider / 'result.json'))
    assert selected == attempt['worker'] and selected['ok'] and selected['symbol'] == symbol
    assert selected['bars_sha256'] == record['raw_source_sha256']
    latest = datetime.now(timezone.utc)
    if directory.parent == root:
        earliest = audit.stamp(audit.read(audit.add(evidence, directory / 'start.json'))['started_at'])

        def actual_clock(value, day, earliest=None, latest=None):
            at = audit.stamp(value)
            assert (earliest is None or at >= earliest) and (latest is None or at <= latest)
            return at
    else:
        earliest = audit.stamp(original['registered_at'])
        actual_clock = audit.frozen.clock

    with patch.object(audit.frozen, 'clock', actual_clock):
        rows, calls = audit.http_rows(vendor / provider, provider, symbol, end, earliest, latest, evidence)
        raw, name = audit.raw_pair(rows, provider, symbol, start, end)
        assert all(raw.date.between(start, end)) and name == record['provider_name']
        pd.testing.assert_frame_equal(pd.read_parquet(audit.add(evidence, selected['bars'], selected['bars_sha256'])),
                                      raw, check_dtype=False, check_exact=True)
        if record['factor_origin'] == 'SAME_SINA_RESPONSE_SET':
            assert provider == 'akshare_sina'
            factor, = [r['file'] for r in rows if urlparse(r['request']['url']).path.endswith('/hfq.js')]
        else:
            assert record['factor_origin'] == 'NEW_BOUNDED_SINA_FACTOR_CALL'
            worker = directory / 'live' / 'factors' / symbol
            result = audit.read(audit.add(evidence, worker / 'result.json'))
            assert result['ok'] and result['symbol'] == symbol
            sources, count = audit.http_rows(worker, 'akshare_sina', symbol, end, earliest, latest, evidence)
            assert count == 1
            calls += count
            factor, = [r['file'] for r in sources]
            assert factor == audit.path(result['source_response'])
        assert calls <= recovery.MAXIMUM_PER_SYMBOL
    assert urlparse(audit.read(factor.with_name('request.json'))['url']).path == f'/realstock/company/{symbol}/hfq.js'
    audit.add(evidence, factor, record['factor_source_sha256'])
    canonical_table = audit.canonical(raw, audit.factors(factor.read_text(), symbol), end)
    pd.testing.assert_frame_equal(pd.read_parquet(audit.add(evidence, table, record['bars_sha256'])),
                                  canonical_table, check_dtype=False, check_exact=True)


def run(protocol, report, pilot=None):
    original, original_data, old, symbols, root, original_requests = recovery.load(protocol)
    if pilot:
        batch = root / pilot
        assert batch.resolve().parent == root and batch.name.startswith('batch-')
        receipt = recovery.read(batch / 'finish.json')
        records = [{k: v for k, v in r.items() if k != 'source_mode'} for r in receipt['rows'] if r['ok']]
        requests = receipt['http_requests']
    else:
        known, missing, _, requests = recovery.inventory(root, original, original_data, old, symbols)
        if missing:
            raise ValueError(f'{len(missing)} identities lack source coverage')
        records = recovery.read(root / 'canonical_manifest.json')
        assert records == [known[symbol] for symbol in symbols]
        assert requests + original_requests <= original['maximum_http_requests']
    assert records
    report.mkdir(parents=True)
    evidence = {}
    for index, row in enumerate(records, 1):
        check_record(row, original, root, evidence)
        if index % 500 == 0:
            print(f'Verified {index}/{len(records)} securities', flush=True)
    details = dict(status='PASS_HISTORICAL_PROVIDER_BYTES_AND_CANONICAL_BARS', completed_at=utcnow(),
                   quote_session=original['day'], stocks_verified=len(records), pilot=bool(pilot),
                   raw_providers=dict(Counter(r['raw_provider'] for r in records)), request_count=requests,
                   evidence_files=len(evidence), retrospective=True, qualified_win_rate=None)
    if not pilot:
        universe = recovery.read(recovery.read(protocol)['universe'])
        eligible = [r for r in universe if r['reason'] is None]
        registry = forward.load_registry()
        models = {name: joblib.load(forward.checked(file, registry['frozen_sha256'][file]))
                  for name, file in original['models'].items()}
        matrix, exclusions = forward.feature_matrix(records, eligible, original['day'])
        rankings = forward.score_four(matrix, models, registry['original_features'], registry['candidate_features'])
        for name, frame in rankings.items():
            frame.to_csv(report / (name + '_ranking.csv'), index=False, mode='x')
        details.update(scored=len(matrix), exclusion_counts=dict(Counter(r['reason'] for r in exclusions)),
                       ranking_sha256={name: sha(report / (name + '_ranking.csv')) for name in rankings})
        assert len(matrix) + len(exclusions) == len(eligible)
    manifest = report / 'evidence_sha256.json'
    write_json(manifest, dict(sorted(evidence.items())))
    details['evidence_sha256'] = sha(manifest)
    write_json(report / 'verification.json', details)
    print(details)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    parser.add_argument('report', type=Path)
    parser.add_argument('--pilot')
    args = parser.parse_args()
    run(args.protocol, args.report, args.pilot)
