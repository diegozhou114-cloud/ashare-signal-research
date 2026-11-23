"""Offline v78 audit: numeric request ordering beyond three-digit sequences.

The original frozen verifier and its failed run remain unchanged.
"""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import joblib
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_forward_v53 import feature_row, name_reason


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(file):
    return json.loads(Path(file).read_text())


def verify(spec_file):
    spec_path = ROOT / spec_file
    spec = read_json(spec_path)
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    result = read_json(public / 'summary.json')
    assert result['spec_sha256'] == sha(spec_path)
    assert subprocess.check_output(['git', 'show', result['registration_commit'] + ':' + spec_file], cwd=ROOT) == spec_path.read_bytes()
    for file, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / file) == digest, file
    universe = sorted((r for r in read_json(ROOT / spec['universe']) if r['reason'] is None), key=lambda r: r['symbol'])
    assert len(universe) == 3052
    assert [r['symbol'] for r in result['records']] == [r['symbol'] for r in universe[:len(result['records'])]]
    assert result['unattempted_symbols'] == [r['symbol'] for r in universe[len(result['records']):]]
    assert datetime.fromisoformat(spec['registered_at']) <= datetime.fromisoformat(result['started_at'])
    cache_summary = read_json(ROOT / spec['cache_summary'])
    cache_audit = read_json(ROOT / spec['cache_audit'])
    assert cache_audit['summary_sha256'] == sha(ROOT / spec['cache_summary'])
    assert cache_audit['status'] == 'PASS_SOURCE_RECEIPTS_AND_DIAGNOSTIC_PARITY'
    cached = {r['symbol']: r for r in cache_summary['records']}
    raw_by_symbol = {}
    for source_directory, manifest in [(ROOT / spec['cache_directory'], cache_summary), (directory, result)]:
        for file, digest in manifest['raw_receipts_sha256'].items():
            assert sha(source_directory / file) == digest, file
        paths = sorted((source_directory / 'http').iterdir(), key=lambda path: int(path.name.split('_')[0]))
        assert len(paths) == manifest['http_requests']
        previous_finish = None
        for sequence, path in enumerate(paths, 1):
            request, receipt = read_json(path / 'request.json'), read_json(path / 'receipt.json')
            assert request['sequence'] == receipt['sequence'] == sequence
            assert request['url'] == receipt['url'] == 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
            assert request['params'] == receipt['params']
            assert receipt['retries'] == receipt['redirects_followed'] == 0
            if previous_finish is not None:
                assert (datetime.fromisoformat(request['started_at']) - previous_finish).total_seconds() >= .49
            previous_finish = datetime.fromisoformat(receipt['finished_at'])
            params = request['params']
            assert params['klt'] == '101' and params['fqt'] in ('0', '2')
            assert params['beg'] == '20250101' and params['end'] == '20261117' and params['lmt'] == '1000'
            market, code = params['secid'].split('.')
            symbol = ('sh' if market == '1' else 'sz') + code
            key = symbol, params['fqt']
            assert key not in raw_by_symbol
            raw_by_symbol[key] = path
            if 'response_sha256' in receipt:
                assert sha(path / 'response.bin') == receipt['response_sha256']
    assert result['http_requests'] <= spec['maximum_requests'] == 5976
    parts, normalized_rows = [], 0
    for record in result['records']:
        if not record['ok']:
            continue
        symbol = record['symbol']
        assert record['cached'] == (symbol in cached)
        if record['cached']:
            for field in ('bars', 'bars_sha256', 'rows', 'first', 'last'):
                assert record[field] == cached[symbol][field]
        frames = []
        for adjustment in ('0', '2'):
            path = raw_by_symbol[(symbol, adjustment)]
            receipt, payload = read_json(path / 'receipt.json'), read_json(path / 'response.bin')
            assert receipt['http_status'] == 200 and receipt['ok'] and payload['rc'] == 0
            data = payload['data']
            assert data['code'] == symbol[2:] and data['market'] == (1 if symbol.startswith('sh') else 0)
            assert data['name'] == record['provider_name']
            cells = [line.split(',') for line in data['klines']]
            assert all(len(c) == 11 for c in cells)
            frame = pd.DataFrame([c[:7] for c in cells], columns=['date', 'open', 'close', 'high', 'low', 'volume', 'amount'])
            for col in frame.columns[1:]:
                frame[col] = pd.to_numeric(frame[col], errors='raise')
            assert np.isfinite(frame.iloc[:, 1:].to_numpy()).all()
            assert not frame.date.duplicated().any() and frame.date.is_monotonic_increasing
            assert frame.date.between(spec['start'], spec['end']).all()
            assert pd.to_datetime(frame.date).dt.dayofweek.lt(5).all()
            assert frame[['open', 'close', 'high', 'low']].gt(0).all().all()
            assert frame[['volume', 'amount']].ge(0).all().all()
            assert frame.high.ge(frame[['open', 'close', 'low']].max(axis=1) - .011).all()
            assert frame.low.le(frame[['open', 'close']].min(axis=1) + .011).all()
            frames.append(frame)
        raw, hfq = frames
        pd.testing.assert_frame_equal(raw[['date', 'volume', 'amount']], hfq[['date', 'volume', 'amount']], check_exact=True)
        shares = raw.volume * 100
        envelope = raw.amount.between(raw.low * (shares - 100).clip(lower=0) * .99, raw.high * (shares + 100) * 1.01)
        assert (envelope & raw.amount.gt(0)).where(shares.gt(0), raw.amount.eq(0)).all()
        expected = hfq[['date', 'open', 'close', 'high', 'low']].copy()
        expected['volume'], expected['amount'] = raw.volume, raw.amount
        for col in ('open', 'close', 'high', 'low'):
            expected['raw_' + col] = raw[col]
        assert sha(ROOT / record['bars']) == record['bars_sha256']
        pd.testing.assert_frame_equal(pd.read_parquet(ROOT / record['bars']), expected, check_exact=True)
        assert record['rows'] == len(raw) and record['first'] == raw.date.iloc[0] and record['last'] == raw.date.iloc[-1]
        assert record['has_end_date'] == (raw.date.iloc[-1] == spec['end'])
        normalized_rows += len(raw)
        values, reason = feature_row(expected, spec['end'])
        reason = name_reason(record['provider_name']) or reason
        assert reason == record['feature_exclusion_reason']
        if reason is None:
            values['date'], values['symbol'] = spec['end'], symbol
            values['turnover20'] = float(raw.amount.tail(20).mean())
            parts.append(values)
    assert result['valid_pairs'] == sum(r['ok'] for r in result['records'])
    assert result['cached_pairs'] == sum(r['ok'] and r['cached'] for r in result['records'])
    assert result['current_end_date_pairs'] == sum(r['ok'] and r['has_end_date'] for r in result['records'])
    assert result['diagnostic_feature_rows'] == len(parts)
    parity = {}
    if result['diagnostic_scores']:
        assert result['source_complete'] and len(result['records']) == 3052
        panel = pd.concat(parts, ignore_index=True).sort_values('symbol').reset_index(drop=True)
        assert sha(directory / 'features.parquet') == result['features_sha256']
        pd.testing.assert_frame_equal(pd.read_parquet(directory / 'features.parquet'), panel, check_exact=True)
        bundles = {name: joblib.load(ROOT / file) for name, file in spec['models'].items()}
        assert set(bundles) == set(result['diagnostic_scores']) == {'asr', 'ridge', 'asr_ranker_v58'}
        for name, bundle in bundles.items():
            assert bundle['features'] == bundles['asr']['features'] and len(bundle['features']) == 66
            values = np.asarray(bundle['model'].predict(panel[bundle['features']].astype('float32')), dtype=float)
            assert np.isfinite(values).all()
            expected = panel[['date', 'symbol', 'turnover20']].assign(score=values).sort_values(['score', 'symbol'], ascending=[False, True]).reset_index(drop=True)
            item = result['diagnostic_scores'][name]
            assert sha(ROOT / item['file']) == item['sha256']
            pd.testing.assert_frame_equal(pd.read_csv(ROOT / item['file']), expected, check_exact=False, rtol=1e-14, atol=1e-14)
            parity[name] = len(expected)
    assert result['new_full_pool_signal_days'] == result['new_training_runs'] == result['new_account_replays'] == 0
    assert not result['historical_pit_complete'] and not result['current_complete_exchange_eligibility_certified']
    assert result['qualified_win_rate'] is result['whole_history_net_metrics'] is None
    output = dict(status='PASS_FIXED_UNIVERSE_SOURCE_AND_SCORING' if result['source_complete'] else 'PASS_INCOMPLETE_SOURCE_EVIDENCE_ONLY',
                  verified_at=datetime.now(timezone.utc).isoformat(), verifier_sha256=sha(Path(__file__)),
                  summary_sha256=sha(public / 'summary.json'), valid_pairs=result['valid_pairs'],
                  prior_verifier_sha256=sha(ROOT / 'research/verify_eastmoney_universe_v78.py'),
                  receipt_ordering='numeric_sequence_prefix; all original sequence and timing assertions retained',
                  normalized_bar_rows=normalized_rows, http_requests=result['http_requests'], cached_pairs=result['cached_pairs'],
                  feature_exclusions=dict(Counter(r['feature_exclusion_reason'] for r in result['records'] if r['ok'] and r['feature_exclusion_reason'])),
                  model_parity_rows=parity, qualified_win_rate=None)
    with (public / 'source_audit.json').open('x') as handle:
        json.dump(output, handle, ensure_ascii=False, indent=2, allow_nan=False); handle.write('\n')
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    verify(sys.argv[1])
