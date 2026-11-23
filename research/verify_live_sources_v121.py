"""Reconstruct live probe prices from HTTP bytes, with diagnostic capture clocks."""
from datetime import datetime, timezone
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd

from asr_eastmoney_pairs_v78 import sha, write_json
import asr_signal_audit_v120 as auditor
import asr_signal_audit_v87 as original

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT / path).read_text())


def run(protocol):
    contract = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for name, digest in contract['frozen_sha256'].items():
        assert sha(ROOT / name) == digest, name
    spec = read(contract['probe_protocol'])
    for name, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / name) == digest, name
    summary = read(contract['summary'])
    assert summary['protocol_sha256'] == sha(ROOT / contract['probe_protocol'])
    assert subprocess.check_output(['git', 'show', summary['registration_commit'] + ':' + contract['probe_protocol']], cwd=ROOT) == (ROOT / contract['probe_protocol']).read_bytes()
    for name, digest in summary['evidence_sha256'].items():
        assert sha(ROOT / name) == digest, name
    assert summary['default_pilot_complete'] and summary['execution_error'] is None
    assert len(summary['results']) == 2 and summary['comparison'] is None
    assert summary['all_children_reaped'] and all(c['returncode'] == 0 and not c['cleanup_needed'] for c in summary['children'])
    captured = original.stamp(summary['finished_at'])
    earliest = original.stamp(spec['registered_at'])
    assert captured <= datetime.now(timezone.utc) and earliest <= captured
    assert spec['end'] < earliest.astimezone(original.LOCAL).date().isoformat()

    def diagnostic_clock(value, day, earliest=None, latest=None):
        assert day == spec['end']
        value = original.stamp(value)
        assert value.astimezone(original.LOCAL).date() == captured.astimezone(original.LOCAL).date()
        assert (earliest is None or value >= earliest) and (latest is None or value <= latest)
        return value

    # Retrieval occurred next morning for an already completed data window.
    # Only this source diagnostic uses that clock; signal-clock checks stay frozen.
    profile = dict(day=spec['end'], history_start=spec['start'], registered_at=spec['registered_at'])
    evidence, unavailable, invalid, checks = {}, {}, dict.fromkeys(original.PROVIDERS, 0), []
    calls = 0
    with patch.object(original, 'clock', side_effect=diagnostic_clock):
        for item, symbol in zip(summary['results'], spec['symbols']):
            row = item['result']
            assert row['symbol'] == symbol and row['ok'] and item['qualified_source_bars']
            actual, _, count = auditor.live_source(row, profile, ROOT / spec['data_directory'] / 'default',
                evidence, unavailable, invalid, captured)
            pd.testing.assert_frame_equal(actual, pd.read_parquet(row['bars']), check_exact=True)
            assert actual.date.iloc[-1] == spec['end'] and len(actual) == 454
            calls += count
            checks.append(dict(symbol=symbol, rows=len(actual), source_bytes_rebuilt=True, selected_provider=row['raw_provider']))
    assert calls == summary['actual_new_http_requests'] == len(summary['http_receipts']) == 11
    assert unavailable == {'akshare_eastmoney': 'ConnectionError'}
    first = summary['results'][0]['route']['attempts']
    assert first[0]['worker']['error_type'] == 'ConnectionError' and first[0]['accepted'] is False
    assert first[1]['accepted'] is True and 0 <= first[1]['fallback_dispatch_gap_seconds'] < 1
    report = dict(status='PASS_V121_LIVE_SOURCE_BYTES_AND_REAL_CONNECTION_FAILURE_FALLBACK',
        verified_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(ROOT / protocol),
        probe_summary_sha256=sha(ROOT / contract['summary']), checks=checks, http_requests_rebuilt=calls,
        actual_failure_type='ConnectionError', timeout_incident_measured=False,
        fallback_dispatch_gap_seconds=first[1]['fallback_dispatch_gap_seconds'], all_children_reaped=True,
        diagnostic_retrieval_clock_only=True, signal_clock_modified=False, new_audit_http_requests=0,
        new_signals=0, new_model_fits=0, new_account_replays=0, qualified_win_rate=None,
        independent_live_factor_fallback_qualified=False, evidence_sha256=evidence)
    write_json(ROOT / contract['output'], report)
    print(json.dumps({k:v for k,v in report.items() if k != 'evidence_sha256'}, ensure_ascii=False))


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Source reconstruction is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
