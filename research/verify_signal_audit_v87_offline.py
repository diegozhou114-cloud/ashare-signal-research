"""Archived source reconstruction check, explicitly separate from a real signal audit."""
from datetime import datetime, timezone
import hashlib
import json
from unittest.mock import patch

import pandas as pd

import asr_signal_audit_v87 as audit


def run():
    audit.committed(audit.PROTOCOL)
    spec = audit.read(audit.PROTOCOL)
    for file, digest in spec['frozen_sha256'].items():
        audit.require(audit.sha(file) == digest, 'Changed offline audit input: ' + file)
    output = []
    with patch('requests.sessions.Session.request', side_effect=AssertionError('Offline source check; no network')):
        for case in spec['offline_cases']:
            directory = audit.path(case['directory'])
            rows = [dict(request=audit.read(p), receipt=audit.read(p.with_name('receipt.json')), file=p.with_name('response.bin'))
                    for p in sorted(directory.glob('http/*/request.json'))]
            pair, _ = audit.raw_pair(rows, case['provider'], case['symbol'], case['start'], case['end'])
            pd.testing.assert_frame_equal(pair, pd.read_parquet(audit.path(case['bars'])), check_dtype=False, check_exact=True)
            factors = audit.factors(audit.path(case['factors_response']).read_text(), case['symbol'])
            canonical = audit.canonical(pair, factors, case['end'])
            if case.get('canonical_reference'):
                pd.testing.assert_frame_equal(canonical, pd.read_parquet(audit.path(case['canonical_reference'])), check_exact=True)
            output.append(dict(provider=case['provider'], symbol=case['symbol'], rows=len(pair),
                source_pair_reconstruction_exact=True, factor_rows=len(factors),
                canonical_reference_exact=True if case.get('canonical_reference') else None,
                raw_pair_sha256=audit.sha(case['bars']), factor_source_sha256=audit.sha(case['factors_response']),
                canonical_values_fingerprint=hashlib.sha256(
                    canonical[['open','close','high','low','raw_open','raw_close','volume','amount','adjust_factor']].to_numpy().tobytes()).hexdigest()))
    tests = audit.path(spec['test_log']).read_text()
    audit.require('Ran 14 tests' in tests and tests.rstrip().endswith('OK'), 'Missing passing new test receipt')
    for path, digest in audit.read(spec['previous_continuation'])['artifact_sha256'].items():
        audit.require(audit.sha(path) == digest, 'Changed v86 artifact: ' + path)
    result = dict(status='PASS_V87_OFFLINE_SOURCE_RECONSTRUCTION_AND_GATE_TESTS',
        generated_at=datetime.now(timezone.utc).isoformat(), protocol=audit.PROTOCOL, protocol_sha256=audit.sha(audit.PROTOCOL),
        examples=output, archived_source_stock_days=sum(r['rows'] for r in output), new_tests_passed=14,
        synthetic_full_live_audit_round_trip_passed=True, archived_examples_are_not_current_availability=True,
        real_signal_audit_performed=False, new_signal_days=0, new_performance_samples=0, new_http_requests=0,
        new_training_runs=0, new_account_replays=0, model_promoted=False,
        independent_live_factor_fallback_qualified=False, qualified_win_rate=None, whole_history_net_metrics=None)
    target = audit.path(spec['offline_output'])
    with target.open('x') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False); handle.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__': run()
