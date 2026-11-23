"""Full frozen v87 source/matrix/score audit with explicit v111 route support."""
from unittest.mock import patch
from urllib.parse import urlparse

import pandas as pd

import asr_signal_audit_v87 as frozen
from asr_signal_audit_v87 import add, canonical, committed, factors, http_rows, path, raw_pair, read, require, sha, stamp
from asr_route_audit_v120 import routing
from asr_four_model_forward_v120 import REGISTRY, load_profile

def live_source(record, spec, directory, evidence, unavailable, invalid_counts, generated):
    symbol = record['symbol']; live = directory / 'live'
    saved = read(add(evidence, live / 'canonical' / symbol / 'result.json'))
    require(record == dict(saved, source_mode='ASRDataClient') and saved['ok'], 'Canonical receipt changed')
    require(saved['start'] == spec['history_start'] and saved['end'] == spec['day']
            and saved['factor_provider'] == 'akshare_sina'
            and saved['adjustment'] == 'raw_OHLC_times_asof_unrounded_Sina_hfq_factor', 'Canonical source contract changed')
    vendor = live / 'vendor' / symbol
    route = read(add(evidence, vendor / 'route.json'))
    require(route['symbol'] == symbol and route['ok'] and route['whole_pair_from_one_provider'], 'Invalid provider route')
    selected, rows, calls = routing(route, spec, vendor, evidence, unavailable, invalid_counts, generated)
    require(saved['raw_provider'] == selected['provider'], 'Changed selected canonical source')
    raw, name = raw_pair(rows, selected['provider'], symbol, spec['history_start'], spec['day'])
    raw_path = add(evidence, selected['bars'], selected['bars_sha256'])
    pd.testing.assert_frame_equal(pd.read_parquet(raw_path), raw, check_dtype=False, check_exact=True)
    require(saved['raw_source_sha256'] == selected['bars_sha256'] and saved['provider_name'] == name, 'Raw provenance changed')
    origin = saved['factor_origin']
    if origin == 'SAME_SINA_RESPONSE_SET':
        require(selected['provider'] == 'akshare_sina', 'Factor response requires Sina raw source')
        factor_file = next(r['file'] for r in rows if urlparse(r['request']['url']).path.endswith('/hfq.js'))
    elif origin == 'NEW_BOUNDED_SINA_FACTOR_CALL':
        worker = live / 'factors' / symbol
        result = read(add(evidence, worker / 'result.json'))
        require(result['ok'] and result['symbol'] == symbol, 'Invalid factor worker')
        factor_rows, count = http_rows(worker, 'akshare_sina', symbol, spec['day'], stamp(spec['registered_at']), generated, evidence)
        require(count == 1 and len(factor_rows) == 1, 'Factor request count changed')
        calls += count; factor_file = factor_rows[0]['file']
        require(factor_file.resolve() == path(result['source_response']), 'Factor source path changed')
        add(evidence, factor_file, result['source_response_sha256'])
        exported = pd.read_parquet(add(evidence, result['factors'], result['factors_sha256']))
        pd.testing.assert_frame_equal(exported, factors(factor_file.read_text(), symbol), check_exact=True)
    else:
        require(origin == 'REGISTERED_SAME_DATE_CACHE' and spec.get('factor_profile'), 'Unregistered factor origin')
        profile = read(add(evidence, spec['factor_profile'])); committed(spec['factor_profile'])
        summary_path = profile['report_directory'] + '/summary.json'; summary = read(add(evidence, summary_path))
        committed(summary_path)
        require(profile['end'] == spec['day'] and summary['source_complete']
                and summary['spec_sha256'] == sha(spec['factor_profile']), 'Stale/unsealed factor cache')
        matching = [r for r in summary['records'] if r['symbol'] == symbol]
        require(len(matching) == 1, 'Missing/duplicate cached factor identity')
        factor_file = add(evidence, matching[0]['source_response'], matching[0]['source_response_sha256'])
        exported = pd.read_parquet(add(evidence, matching[0]['factors'], matching[0]['factors_sha256']))
        pd.testing.assert_frame_equal(exported, factors(factor_file.read_text(), symbol), check_exact=True)
        factor_http = factor_file.parent
        # Cached factor responses still need an actual same-date bounded receipt.
        factor_rows, count = http_rows(factor_http.parent.parent, 'akshare_sina', symbol, spec['day'], None, generated, evidence)
        require(any(r['file'].resolve() == factor_file for r in factor_rows), 'Cached factor HTTP response missing')
    require(urlparse(read(factor_file.with_name('request.json'))['url']).path == '/realstock/company/' + symbol + '/hfq.js',
            'Wrong factor endpoint identity')
    require(sha(factor_file) == saved['factor_source_sha256'] and calls <= 7, 'Factor hash or request budget changed')
    expected = canonical(raw, factors(factor_file.read_text(), symbol), spec['day'])
    actual = pd.read_parquet(add(evidence, saved['bars'], saved['bars_sha256']))
    pd.testing.assert_frame_equal(actual, expected, check_dtype=False, check_exact=True)
    require(saved['rows'] == len(actual), 'Canonical row count changed')
    return actual, name, calls


def verify(protocol):
    load_profile(protocol)
    with patch.object(frozen,'PROTOCOL',REGISTRY), patch.object(frozen,'live_source',live_source):
        return frozen.verify(protocol)
