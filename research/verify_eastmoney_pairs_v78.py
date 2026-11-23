"""Offline reconstruction of v78 source receipts and frozen-model parity.

Does not call the collector, download data, train, evaluate targets, or run old audits.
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


def verify(spec_file):
    spec_path = ROOT / spec_file
    spec = json.loads(spec_path.read_text())
    public, directory = ROOT / spec['report_directory'], ROOT / spec['data_directory']
    summary_path = public / 'summary.json'
    summary = json.loads(summary_path.read_text())
    commit = summary['registration_commit']
    assert subprocess.check_output(['git', 'show', commit + ':' + spec_file], cwd=ROOT) == spec_path.read_bytes()
    assert summary['spec_sha256'] == sha(spec_path)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / file) == digest, file
    eligible = {r['symbol']: r for r in json.loads((ROOT / spec['universe']).read_text()) if r['reason'] is None}
    assert len(eligible) == 3052
    selected = list(spec['pilot_symbols'])
    for prefix in ('sh600', 'sh601', 'sh603', 'sh605', 'sz000', 'sz001', 'sz002', 'sz003'):
        candidates = sorted((s for s in eligible if s.startswith(prefix) and s not in selected),
                            key=lambda s: (hashlib.sha256(('asr-v78-source-only:' + s).encode()).hexdigest(), s))
        selected.extend(candidates[:8 - sum(s.startswith(prefix) for s in selected)])
    assert spec['samples'] == [eligible[s] for s in selected]
    assert len(selected) == len(set(selected)) == 64
    assert datetime.fromisoformat(spec['registered_at']) <= datetime.fromisoformat(summary['started_at'])
    assert summary['attempted_symbols'] == len(summary['records'])
    assert summary['unattempted_symbols'] == selected[len(summary['records']):]
    for relative, digest in summary['raw_receipts_sha256'].items():
        assert sha(directory / relative) == digest, relative
    http_dirs = sorted((directory / 'http').iterdir())
    assert len(http_dirs) == summary['http_requests'] <= 128
    requests_by_pair = {}
    previous_finish = None
    for ordinal, path in enumerate(http_dirs, 1):
        request = json.loads((path / 'request.json').read_text())
        receipt = json.loads((path / 'receipt.json').read_text())
        assert receipt['sequence'] == request['sequence'] == ordinal
        assert request['url'] == 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
        assert receipt['retries'] == receipt['redirects_followed'] == 0
        assert receipt['params'] == request['params']
        params = request['params']
        assert params['klt'] == '101' and params['fqt'] in ('0', '2') and params['lmt'] == '1000'
        assert params['beg'] == spec['start'].replace('-', '') and params['end'] == spec['end'].replace('-', '')
        started, finished = map(datetime.fromisoformat, [receipt['started_at'], receipt['finished_at']])
        if previous_finish is not None:
            assert (started - previous_finish).total_seconds() >= .49
        previous_finish = finished
        market, code = params['secid'].split('.')
        symbol = ('sh' if market == '1' else 'sz') + code
        assert symbol in selected and market in ('0', '1')
        key = symbol, params['fqt']
        assert key not in requests_by_pair
        requests_by_pair[key] = path
        if 'response_sha256' in receipt:
            assert receipt['response_sha256'] == sha(path / 'response.bin')
    total_rows, feature_parts = 0, []
    for index, record in enumerate(summary['records']):
        symbol = record['symbol']
        assert symbol == selected[index]
        if not record['ok']:
            continue
        frames = []
        for adjustment in ('0', '2'):
            path = requests_by_pair[(symbol, adjustment)]
            receipt = json.loads((path / 'receipt.json').read_text())
            assert receipt['http_status'] == 200 and receipt['ok']
            payload = json.loads((path / 'response.bin').read_bytes())
            assert payload['rc'] == 0
            data = payload['data']
            assert data['code'] == symbol[2:] and data['market'] == (1 if symbol.startswith('sh') else 0)
            assert data['name'] == record['provider_name']
            cells = [line.split(',') for line in data['klines']]
            assert all(len(row) == 11 for row in cells)
            frame = pd.DataFrame([row[:7] for row in cells], columns=['date', 'open', 'close', 'high', 'low', 'volume', 'amount'])
            for col in frame.columns[1:]:
                frame[col] = pd.to_numeric(frame[col], errors='raise')
            assert np.isfinite(frame.iloc[:, 1:].to_numpy()).all()
            assert not frame.date.duplicated().any() and frame.date.is_monotonic_increasing
            assert frame.date.between(spec['start'], spec['end']).all()
            assert pd.to_datetime(frame.date).dt.dayofweek.lt(5).all()
            assert frame[['open', 'close', 'high', 'low']].gt(0).all().all()
            assert frame.high.ge(frame[['open', 'close', 'low']].max(axis=1) - .011).all()
            assert frame.low.le(frame[['open', 'close']].min(axis=1) + .011).all()
            assert frame[['volume', 'amount']].ge(0).all().all()
            frames.append(frame)
        raw, hfq = frames
        pd.testing.assert_frame_equal(raw[['date', 'volume', 'amount']], hfq[['date', 'volume', 'amount']], check_exact=True)
        shares = raw.volume * 100
        valid_amount = raw.amount.between(raw.low * (shares - 100).clip(lower=0) * .99, raw.high * (shares + 100) * 1.01)
        assert (valid_amount & raw.amount.gt(0)).where(shares.gt(0), raw.amount.eq(0)).all()
        expected = hfq[['date', 'open', 'close', 'high', 'low']].copy()
        expected['volume'], expected['amount'] = raw.volume, raw.amount
        for col in ('open', 'close', 'high', 'low'):
            expected['raw_' + col] = raw[col]
        assert record['bars_sha256'] == sha(ROOT / record['bars'])
        pd.testing.assert_frame_equal(pd.read_parquet(ROOT / record['bars']), expected, check_exact=True)
        assert record['rows'] == len(raw) and record['first'] == raw.date.iloc[0] and record['last'] == raw.date.iloc[-1]
        assert record['has_end_date'] == (raw.date.iloc[-1] == spec['end'])
        total_rows += len(raw)
        values, reason = feature_row(expected, spec['end'])
        reason = name_reason(record['provider_name']) or reason
        assert record['feature_exclusion_reason'] == reason
        if reason is None:
            values['date'], values['symbol'] = spec['end'], symbol
            values['turnover20'] = float(raw.amount.tail(20).mean())
            feature_parts.append(values)
    assert summary['valid_pairs'] == sum(r['ok'] for r in summary['records'])
    assert summary['current_end_date_pairs'] == sum(r['ok'] and r['has_end_date'] for r in summary['records'])
    assert summary['diagnostic_feature_rows'] == len(feature_parts)
    parity = {}
    if summary['diagnostic_scores']:
        assert summary['sample_complete'] and len(feature_parts) > 0
        panel = pd.concat(feature_parts, ignore_index=True).sort_values('symbol').reset_index(drop=True)
        assert sha(directory / 'features.parquet') == summary['features_sha256']
        pd.testing.assert_frame_equal(pd.read_parquet(directory / 'features.parquet'), panel, check_exact=True)
        bundles = {name: joblib.load(ROOT / file) for name, file in spec['models'].items()}
        assert set(bundles) == set(summary['diagnostic_scores']) == {'asr', 'ridge', 'asr_ranker_v58'}
        columns = bundles['asr']['features']
        for name, bundle in bundles.items():
            assert bundle['features'] == columns and len(columns) == 66
            values = np.asarray(bundle['model'].predict(panel[columns].astype('float32')), dtype=float)
            assert np.isfinite(values).all()
            expected = panel[['date', 'symbol', 'turnover20']].assign(score=values).sort_values(['score', 'symbol'], ascending=[False, True]).reset_index(drop=True)
            item = summary['diagnostic_scores'][name]
            assert sha(ROOT / item['file']) == item['sha256']
            actual = pd.read_csv(ROOT / item['file'])
            pd.testing.assert_frame_equal(actual, expected, check_exact=False, rtol=1e-14, atol=1e-14)
            parity[name] = dict(rows=len(actual), same_input_and_frozen_model_parity=True)
    assert summary['new_full_pool_signal_days'] == summary['new_training_runs'] == summary['new_account_replays'] == 0
    assert not summary['full_pool_validated'] and not summary['historical_pit_complete']
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    result = dict(status='PASS_SOURCE_RECEIPTS_AND_DIAGNOSTIC_PARITY' if summary['sample_complete'] else 'PASS_INCOMPLETE_SOURCE_EVIDENCE_ONLY',
                  verified_at=datetime.now(timezone.utc).isoformat(), verifier_sha256=sha(Path(__file__)),
                  summary_sha256=sha(summary_path), valid_pairs=summary['valid_pairs'],
                  normalized_bar_rows=total_rows, http_requests=summary['http_requests'],
                  complete_pair_prefix_counts=dict(Counter(r['symbol'][:5] for r in summary['records'] if r['ok'])),
                  diagnostic_model_parity=parity, qualified_win_rate=None)
    with (public / 'source_audit.json').open('x') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    verify(sys.argv[1])
