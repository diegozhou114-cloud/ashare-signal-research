"""Offline reparse of all six historical gap-source responses; no pilot import."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch
from urllib.parse import urlparse

import numpy as np
import pandas as pd
from akshare.stock import stock_zh_a_sina as sina_sdk

from asr_akshare_router_live import history_payload
from asr_akshare_router_v79 import canonical
from asr_eastmoney_pairs_v78 import validate_pair
from asr_sina_factors_v79 import normalize_factor_response

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def prohibited(*args, **kwargs):
    raise AssertionError('Historical source audit must be offline')


def verify(protocol):
    audit = read(protocol)
    for path, digest in audit['frozen_sha256'].items():
        assert sha(path) == digest, path
    spec = read(audit['producer_protocol'])
    summary = read(audit['summary'])
    assert summary['protocol_sha256'] == sha(audit['producer_protocol'])
    for path, digest in {**spec['frozen_sha256'], **summary['evidence_sha256']}.items():
        assert sha(path) == digest, path
    output = ROOT / audit['output']
    if output.exists():
        raise FileExistsError('Never overwrite historical source audit')
    assert len(summary['cases']) == len(spec['cases']) == 3
    assert summary['target_bar_candidates'] == 0
    assert summary['actual_http_requests'] == 21 <= spec['maximum_http_requests']
    directory = ROOT / spec['data_directory']
    assert len(list(directory.rglob('http/*/request.json'))) == 21
    assert not list(directory.rglob('source_mode.json'))
    for request_path in directory.rglob('http/*/request.json'):
        request = read(request_path)
        receipt = read(request_path.with_name('receipt.json'))
        assert receipt['ok'] and receipt['http_status'] == 200
        assert receipt['retries'] == receipt['redirects_followed'] == 0
        assert receipt['response_sha256'] == sha(request_path.with_name('response.bin'))
        assert request['started_at'] >= spec['registered_at']
    calendar = pd.read_csv(ROOT / spec['calendar']).date.tolist()
    queue = pd.read_csv(ROOT / spec['source_queue'])
    first = queue.drop_duplicates(['date', 'symbol']).head(3)
    assert list(zip(first.date, first.symbol)) == [(c['date'], c['symbol']) for c in spec['cases']]
    checks = []
    for expected, result in zip(spec['cases'], summary['cases']):
        for key, value in expected.items():
            assert result[key] == value
        assert result['historical_gap_resolved'] is False and result['selected_provider'] is None
        if expected['reasons'] == ['MISSING_PREVIOUS_SESSION']:
            assert expected['required_session'] == calendar[calendar.index(expected['date']) - 1]
        else:
            assert expected['required_session'] == expected['date']
        assert [a['provider'] for a in result['attempts']] == ['akshare_eastmoney', 'akshare_sina']
        counts = []
        for attempt in result['attempts']:
            worker = attempt['worker']
            assert worker['ok'] and worker['symbol'] == expected['symbol']
            source = Path(worker['bars']).parent
            request = read(source / 'worker_request.json')
            assert 'replay_http' not in request
            assert all(request[k] == expected[k] for k in ('symbol', 'start', 'end'))
            actual = pd.read_parquet(worker['bars'])
            assert sha(worker['bars']) == worker['bars_sha256']
            if attempt['provider'] == 'akshare_eastmoney':
                payloads = []
                for index, adjustment in [('01', '0'), ('02', '2')]:
                    req = read(source / 'http' / index / 'request.json')
                    assert req['params']['fqt'] == adjustment
                    assert req['params']['beg'] == expected['start'].replace('-', '')
                    assert req['params']['end'] == expected['end'].replace('-', '')
                    payload = read(source / 'http' / index / 'response.bin')
                    payload['data']['klines'] = [','.join(k.split(',')[:11]) for k in payload['data']['klines']]
                    payloads.append(json.dumps(payload).encode())
                rebuilt, _ = validate_pair(*payloads, expected['symbol'], expected['start'], expected['end'])
                pd.testing.assert_frame_equal(actual, rebuilt, check_exact=True, check_dtype=False)
            else:
                encoded = [history_payload((source / 'http' / i / 'response.bin').read_text(), expected['symbol']) for i in ('01', '03')]
                assert encoded[0] == encoded[1]
                js = sina_sdk.py_mini_racer.MiniRacer()
                try:
                    js.eval(sina_sdk.hk_js_decode)
                    decoded = js.call('d', encoded[0])
                finally:
                    js.close()
                raw = canonical(pd.DataFrame(decoded), volume_in_shares=True)
                raw = raw[raw.date.between(expected['start'], expected['end'])].reset_index(drop=True)
                assert raw.date.tolist() == actual.date.tolist()
                factor_path = source / 'http/05/response.bin'
                req = read(factor_path.with_name('request.json'))
                assert urlparse(req['url']).path == f"/realstock/company/{expected['symbol']}/hfq.js"
                factors = normalize_factor_response(factor_path.read_text(), expected['symbol'])
                aligned = pd.merge_asof(pd.DataFrame({'date': pd.to_datetime(raw.date)}),
                    factors.assign(date=pd.to_datetime(factors.date)), on='date', direction='backward')
                assert aligned.factor.notna().all()
                for field in ('open', 'high', 'low', 'close'):
                    np.testing.assert_array_equal(actual['raw_' + field], raw[field].round(2))
                    np.testing.assert_array_equal(actual[field], (raw[field] * aligned.factor).round(2))
                for field in ('volume', 'amount'):
                    np.testing.assert_array_equal(actual[field], raw[field])
            assert actual.date.is_unique and actual.date.is_monotonic_increasing
            assert actual.date.between(expected['start'], expected['end']).all()
            assert not actual.date.eq(expected['required_session']).any()
            assert attempt['availability']['target_rows'] == 0
            assert attempt['availability']['source_bar_present'] is False
            assert attempt['availability']['absence_proves_suspension'] is False
            counts.append(len(actual))
        assert result['attempts'][0]['worker']['finished_at'] <= result['attempts'][1]['worker']['started_at']
        checks.append(dict(symbol=expected['symbol'], required_session=expected['required_session'],
                           source_rows=counts, both_sources_lack_target=True, status_still_unknown=True))
    with output.open('x') as out:
        json.dump(dict(status='PASS_21_REAL_RESPONSES_AND_6_RAW_TABLES_TARGET_GAPS_REMAIN_UNKNOWN',
            verified_at=datetime.now(timezone.utc).isoformat(), audit_protocol_sha256=sha(protocol),
            auditor_sha256=sha('research/verify_historical_gaps_v110.py'), summary_sha256=sha(audit['summary']),
            checks=checks, independently_reparsed_http_responses=21, new_http_requests=0,
            model_changed=False, new_account_replays=0, qualified_win_rate=None), out, ensure_ascii=False, indent=2)
        out.write('\n')
    print(output.relative_to(ROOT))


if __name__ == '__main__':
    with patch.object(socket.socket, 'connect', prohibited), patch.object(socket.socket, 'connect_ex', prohibited), patch.object(socket, 'getaddrinfo', prohibited):
        verify(sys.argv[1])
