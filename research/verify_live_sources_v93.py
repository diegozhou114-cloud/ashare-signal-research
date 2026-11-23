"""Reparse the completed v93 public captures without any network access."""
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch
from urllib.parse import urlparse

import numpy as np
import pandas as pd
from akshare.stock import stock_zh_a_sina as sina_sdk

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_akshare_router_live import history_payload
from asr_akshare_router_v79 import canonical
from asr_eastmoney_pairs_v78 import sha, utcnow, validate_pair, write_json
from asr_sina_factors_v79 import canonical_bars, normalize_factor_response
from research.probe_akshare_live_v93 import check_bars, compare


def read(path):
    return json.loads(Path(path).read_text())


def prohibited(*args, **kwargs):
    raise AssertionError('The source verification is offline')


def verify(protocol):
    spec = read(ROOT / protocol)
    report = ROOT / spec['report_directory'] / 'summary.json'
    summary = read(report)
    assert summary['spec_sha256'] == sha(ROOT / protocol)
    for p, digest in {**spec['frozen_sha256'], **summary['evidence_sha256']}.items():
        assert sha(ROOT / p) == digest, p
    assert summary['execution_error'] is None and len(summary['results']) == 3
    assert summary['actual_new_http_requests'] == len(summary['http_receipts']) == 11
    assert summary['actual_new_http_requests'] <= spec['maximum_new_http_requests']
    assert len(summary['children']) == 5 and summary['all_children_reaped']
    assert all(p['returncode'] == 0 and not p['parent_cleanup_needed'] for p in summary['children'])
    for child in summary['children']:
        request = read(child['command'][-1])
        assert len(child['command']) == 4 and child['command'][2] == '--worker'
        assert Path(child['command'][1]).name in ('asr_akshare_router_live.py', 'asr_sina_factors_v79.py')
        assert 'replay_http' not in request
    directory = ROOT / spec['data_directory']
    assert not list(directory.rglob('source_mode.json'))
    for entry in summary['http_receipts']:
        receipt = read((ROOT / entry['request']).with_name('receipt.json'))
        assert receipt == entry['receipt']
        assert receipt['ok'] and receipt['http_status'] == 200
        assert receipt['retries'] == receipt['redirects_followed'] == 0
        assert sha((ROOT / entry['request']).with_name('response.bin')) == receipt['response_sha256']

    checks = []
    for row in summary['results']:
        result, route = row['result'], row['route']
        symbol, provider = result['symbol'], result['raw_provider']
        assert result['ok'] and row['qualified_source_bars'] and route['whole_pair_from_one_provider']
        selected = next(a for a in route['attempts'] if a.get('ok'))
        source = pd.read_parquet(selected['bars'])
        source_directory = Path(selected['bars']).parent
        assert sha(selected['bars']) == selected['bars_sha256'] == result['raw_source_sha256']
        if provider == 'akshare_eastmoney':
            bodies = []
            for index, adjustment in [('01', '0'), ('02', '2')]:
                path = source_directory / 'http' / index
                request = read(path / 'request.json')
                params = request['params']
                expected_secid = ('1.' if symbol.startswith('sh') else '0.') + symbol[2:]
                assert params['secid'] == expected_secid and params['fqt'] == adjustment
                assert params['beg'] == spec['start'].replace('-', '') and params['end'] == spec['end'].replace('-', '')
                payload = read(path / 'response.bin')
                payload['data']['klines'] = [','.join(k.split(',')[:11]) for k in payload['data']['klines']]
                bodies.append(json.dumps(payload).encode())
            reparsed, facts = validate_pair(*bodies, symbol, spec['start'], spec['end'])
            pd.testing.assert_frame_equal(source, reparsed, check_exact=True, check_dtype=False)
            assert facts['has_end_date']
            factor_source = directory / 'default' / 'factors' / symbol / 'http/01/response.bin'
        else:
            assert provider == 'akshare_sina'
            histories = [(source_directory / 'http' / i / 'response.bin').read_text() for i in ['01', '03']]
            encoded = [history_payload(t, symbol) for t in histories]
            assert encoded[0] == encoded[1]
            js = sina_sdk.py_mini_racer.MiniRacer()
            try:
                js.eval(sina_sdk.hk_js_decode)
                decoded = js.call('d', encoded[0])
            finally:
                js.close()
            original = canonical(pd.DataFrame(decoded), volume_in_shares=True)
            original = original[original.date.between(spec['start'], spec['end'])].reset_index(drop=True)
            assert source.date.tolist() == original.date.tolist()
            for c in ['open', 'close', 'high', 'low']:
                np.testing.assert_array_equal(source['raw_' + c], original[c].round(2))
            for c in ['volume', 'amount']:
                np.testing.assert_array_equal(source[c], original[c])
            factor_source = source_directory / 'http/05/response.bin'
        request = read(factor_source.with_name('request.json'))
        assert urlparse(request['url']).path == f'/realstock/company/{symbol}/hfq.js'
        assert sha(factor_source) == result['factor_source_sha256']
        factors = normalize_factor_response(factor_source.read_text(), symbol)
        expected = canonical_bars(source, factors, spec['end'])
        actual = pd.read_parquet(result['bars'])
        pd.testing.assert_frame_equal(actual, expected, check_exact=True)
        assert check_bars(actual, spec['start'], spec['end']) == row['bar_checks']
        checks.append(dict(symbol=symbol, provider=provider, rows=len(actual),
                           source_raw_values_reparsed=True, canonical_prices_recomputed=True))
    a, _, b = summary['results']
    assert a['mode'] == 'LIVE_DEFAULT_NO_FAULT_INJECTION' and b['mode'] == 'LIVE_BACKUP_CONTROLLED_PRIMARY_SKIP'
    assert b['route']['attempts'][0]['skipped'] and b['route']['attempts'][0]['provider'] == 'akshare_eastmoney'
    assert compare(pd.read_parquet(a['result']['bars']), pd.read_parquet(b['result']['bars']), spec['end']) == summary['comparison']
    assert summary['comparison']['passed']
    output = dict(status='PASS_LIVE_SOURCE_REPARSE_AND_CANONICAL_PRICE_CHECK', verified_at=utcnow(),
                  summary_sha256=sha(report), verifier_sha256=sha(Path(__file__)), checks=checks,
                  preserved_evidence_files=len(summary['evidence_sha256']), external_http_requests=0,
                  no_worker_commands_or_network_responses_replaced=True,
                  controlled_backup_is_not_observed_timeout=True,
                  independent_factor_live_fallback_qualified=False, qualified_win_rate=None)
    write_json(ROOT / spec['report_directory'] / 'source_verification.json', output)
    print(json.dumps(output, ensure_ascii=False))


if __name__ == '__main__':
    with patch.object(socket.socket, 'connect', prohibited), patch.object(socket.socket, 'connect_ex', prohibited), \
            patch.object(socket, 'getaddrinfo', prohibited):
        verify(sys.argv[1])
