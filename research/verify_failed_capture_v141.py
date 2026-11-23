"""Reconstruct the failed live cohort without issuing any market request."""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from asr_four_model_forward_v141 import load_profile, frozen
from asr_route_audit_v124 import accepted_coverage
from asr_signal_audit_v87 import add, http_rows, raw_pair, read, require, sha, stamp


def run(protocol):
    frozen.committed(ROOT / protocol)
    rules = read(protocol)
    for name, digest in rules['frozen_sha256'].items():
        require(sha(name) == digest, 'Changed failure audit input: ' + name)
    spec, _ = load_profile(rules['capture_protocol'])
    sources = read(spec['report_directory'] + '/sources.json')
    failure = read(spec['report_directory'] + '/failed_capture.json')
    eligible, _, _ = frozen.current_context(spec)
    require([r['symbol'] for r in sources] == [r['symbol'] for r in eligible], 'Changed full denominator')
    require(not any(r['ok'] for r in sources) and not (ROOT / spec['signal']).exists(), 'Failed pool published a signal')
    require(len(sources) == 3052 and failure == dict(status='INCOMPLETE_CURRENT_SOURCE_NO_SIGNAL',
        requested=len(sources), known_sources=0, new_http_requests=16), 'Unexpected failed-cohort scope')
    require(all(r['reason'] == 'NOT_ATTEMPTED_AFTER_THREE_FAILURES' for r in sources[3:]),
        'Source stop did not preserve remaining identities')
    evidence, unavailable, summaries, calls = {}, {}, [], 0
    generated = datetime.now(timezone.utc)
    for record in sources[:3]:
        symbol = record['symbol']; vendor = ROOT / spec['data_directory'] / 'live/vendor' / symbol
        route = read(add(evidence, vendor / 'route.json'))
        require(route['symbol'] == symbol and route['required_sessions'] == [spec['day']]
            and route['start'] == spec['history_start'] and route['end'] == spec['day']
            and route['minimum_rows'] == 1 and route['absence_proves_suspension'] is False
            and route['ok'] is False and route['selected_provider'] is None, 'Changed failed route')
        require(len(route['attempts']) == 2, 'Missing fallback attempt')
        details = []
        for provider, attempt in zip(('akshare_eastmoney', 'akshare_sina'), route['attempts'], strict=True):
            require(attempt['provider'] == provider, 'Wrong provider order')
            if provider in unavailable:
                require(attempt == dict(provider=provider, skipped=True, reason=unavailable[provider]), 'Wrong circuit skip')
                continue
            worker = vendor / provider
            request = read(add(evidence, worker / 'worker_request.json'))
            require(request == dict(directory=str(worker.resolve()), provider=provider, symbol=symbol,
                start=spec['history_start'], end=spec['day']), 'Worker request changed')
            result = read(add(evidence, worker / 'result.json'))
            require(attempt['worker'] == result and attempt['accepted'] is False, 'Worker result changed')
            rows, count = http_rows(worker, provider, symbol, spec['day'], stamp(spec['registered_at']),
                generated, evidence, successful=result['ok'])
            calls += count
            detail = dict(provider=provider, requests=count, ok=result['ok'],
                fallback_dispatch_gap_seconds=attempt['fallback_dispatch_gap_seconds'])
            if result['ok']:
                raw, _ = raw_pair(rows, provider, symbol, spec['history_start'], spec['day'])
                actual = pd.read_parquet(add(evidence, result['bars'], result['bars_sha256']))
                pd.testing.assert_frame_equal(actual, raw, check_dtype=False, check_exact=True)
                require(not accepted_coverage(attempt, actual, [spec['day']], 1), 'Stale source accepted')
                require(actual.date.max() == '2026-11-18', 'Different observed data recency')
                detail.update(last_session=actual.date.max(), reconstructed_rows=len(actual),
                    missing_required_sessions=attempt['coverage']['missing_required_sessions'])
            else:
                require(provider == 'akshare_eastmoney' and result['category'] == 'UNAVAILABLE'
                    and result['error_type'] == 'ConnectionError', 'Different live source failure')
                unavailable[provider] = result['error_type']
            details.append(detail)
        require(route['unavailable_for_remainder_of_run'] == unavailable, 'Changed batch circuit')
        summaries.append(dict(symbol=symbol, attempts=details))
    require(calls == failure['new_http_requests'], 'Wrong HTTP accounting')
    for name in (rules['capture_protocol'], spec['report_directory'] + '/sources.json',
                 spec['report_directory'] + '/failed_capture.json', protocol):
        add(evidence, name)
    target = ROOT / rules['output']
    target.parent.mkdir(parents=True, exist_ok=True)
    report = dict(status='PASS_FAILED_CAPTURE_SOURCE_RECONSTRUCTION_NO_SIGNAL',
        verified_at=generated.isoformat(), full_requested_pool=len(sources), attempted_symbols=3,
        unattempted_after_circuit=len(sources)-3, new_http_requests=calls, fallback_evidence=summaries,
        failed_capture_preserved=True, new_signal_days=0, qualified_win_rate=None,
        source_updated_through='2026-11-18', model_promoted=False, evidence_sha256=evidence)
    with target.open('x') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2); stream.write('\n')
    print(json.dumps({k:v for k,v in report.items() if k != 'evidence_sha256'}, ensure_ascii=False))


if __name__ == '__main__': run(sys.argv[1])
