"""Offline fault injection through the frozen ASR client and provider supervisor.

Only this diagnostic replaces child commands and transport responses. No model,
live collector, source policy, or existing evidence is changed.
"""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from unittest.mock import patch

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import asr_akshare_router_live as live
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_market_data import ASRDataClient


def read(path):
    return json.loads(Path(path).read_text())


def child(mode, request_file):
    request = read(request_file)
    directory = Path(request['directory'])

    def prohibited(*args, **kwargs):
        raise AssertionError('v89 diagnostic prohibits all external network access')

    # Replay is intercepted at requests; these guards also catch any escape.
    socket.socket.connect = socket.socket.connect_ex = prohibited
    socket.getaddrinfo = prohibited
    if mode == 'hard_deadline':
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        write_json(directory / 'injected_hang.json', dict(
            synthetic=True, pid=os.getpid(), sigterm_ignored=True,
            ready_at=datetime.now(timezone.utc).isoformat()))
        while True:
            signal.pause()
    elif mode == 'read_timeout':
        def timeout(session, method, url, **kwargs):
            write_json(directory / 'injected_transport.json', dict(
                synthetic=True, method=method, url=url,
                timeout=kwargs.get('timeout'), allow_redirects=kwargs.get('allow_redirects')))
            raise requests.ReadTimeout('V89_INJECTED_READ_TIMEOUT_NOT_A_LIVE_OUTAGE')
        requests.sessions.Session.request = timeout
    elif mode != 'replay':
        raise ValueError('Unknown diagnostic mode')
    live.worker(request_file)


def run(protocol):
    spec = read(ROOT / protocol)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git', 'show', commit + ':' + protocol], cwd=ROOT) != (ROOT / protocol).read_bytes():
        raise ValueError('Register the fault-injection protocol before running it')
    for path, digest in spec['frozen_sha256'].items():
        if sha(ROOT / path) != digest:
            raise ValueError('Changed frozen input: ' + path)
    if live.base.DEADLINES != spec['provider_deadlines_seconds']:
        raise ValueError('Changed operational provider deadlines')
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if directory.exists() or public.exists():
        raise FileExistsError('Diagnostic output directories must both be new')
    directory.mkdir(parents=True)
    public.mkdir(parents=True)
    original_run, original_popen = live.run_provider, subprocess.Popen
    processes, scenarios = [], []
    references = {r['symbol']: r for r in read(ROOT / spec['reference_summary'])['records']}

    for case in spec['scenarios']:
        case_directory = directory / case['id']
        client = ASRDataClient(case_directory, spec['factor_profile'] if case['use_factor_cache'] else None)
        case_events, records = [], []

        def attempt(target, provider, symbol, start, end):
            # The production DataRouter and run_provider execute unmodified.
            mode = case['faults'].get(provider, 'replay')
            if any(p.poll() is None for p in processes):
                raise AssertionError('A previous provider child is still running')
            event = dict(provider=provider, symbol=symbol, mode=mode,
                         started_monotonic=time.monotonic(), child_reaped_before_start=True)

            def spawn(command, **kwargs):
                expected = [sys.executable, str(Path(live.__file__).resolve()), '--worker']
                if command[:3] != expected:
                    raise AssertionError('Unexpected production child command')
                process = original_popen([
                    sys.executable, str(Path(__file__).resolve()), '--child', mode, command[3]
                ], **kwargs)
                processes.append(process)
                event['pid'] = process.pid
                return process

            replay = spec['replays'][provider][symbol] if mode == 'replay' else None
            with patch.object(live.subprocess, 'Popen', side_effect=spawn):
                result = original_run(target, provider, symbol, start, end, replay_http=replay)
            event.update(ended_monotonic=time.monotonic(), returncode=processes[-1].poll(),
                         ok=result['ok'], error_type=result.get('error_type'))
            if event['returncode'] is None:
                raise AssertionError('Supervisor returned before reaping the child')
            if mode == 'hard_deadline':
                marker = read(Path(target) / 'injected_hang.json')
                assert marker['pid'] == event['pid'] and marker['sigterm_ignored']
                assert result['error_type'] == 'HARD_DEADLINE' and result['child_reaped']
                assert event['returncode'] == -signal.SIGKILL
                assert event['ended_monotonic'] - event['started_monotonic'] >= live.base.DEADLINES[provider]
            if mode == 'read_timeout':
                injected = read(Path(target) / 'injected_transport.json')
                assert injected['timeout'] == [3, 5] and injected['allow_redirects'] is False
                assert result['error_type'] == 'ReadTimeout' and result['category'] == 'UNAVAILABLE'
            case_events.append(event)
            return result

        try:
            with patch.object(live, 'run_provider', side_effect=attempt), \
                 patch('asr_market_data.collect_one', side_effect=AssertionError('No new factor requests allowed')):
                for symbol in case['symbols']:
                    result = client.fetch(symbol, spec['start'], spec['end'])
                    records.append(result)
                    route = read(case_directory / 'vendor' / symbol / 'route.json')
                    assert route['whole_pair_from_one_provider']
                    assert result['ok'] == case['expected_ok']
                    assert result['raw_provider'] == case['expected_provider']
                    if result['ok']:
                        reference = references[symbol]
                        assert sha(ROOT / reference['bars']) == reference['bars_sha256']
                        actual = pd.read_parquet(result['bars'])
                        expected = pd.read_parquet(ROOT / reference['bars'])
                        assert actual.date.tolist() == expected.date.tolist()
                        columns = ['raw_open', 'raw_close', 'raw_high', 'raw_low',
                                   'open', 'close', 'high', 'low', 'adjust_factor']
                        np.testing.assert_array_equal(actual[columns], expected[columns])
                    else:
                        assert result['reason'] == 'ALL_RAW_PROVIDERS_FAILED' and 'bars' not in result
            order = [e['provider'] for e in case_events]
            assert order == case['expected_attempt_order'], (case['id'], order)
            gaps = []
            for previous, current in zip(case_events, case_events[1:]):
                if previous['symbol'] == current['symbol'] and not previous['ok']:
                    gap = current['started_monotonic'] - previous['ended_monotonic']
                    assert 0 <= gap <= spec['maximum_fallback_dispatch_gap_seconds']
                    gaps.append(gap)
            if len(case['symbols']) > 1:
                second = read(case_directory / 'vendor' / case['symbols'][1] / 'route.json')
                assert second['attempts'][0]['skipped']
                assert second['attempts'][0]['reason'] == 'HARD_DEADLINE'
            scenarios.append(dict(id=case['id'], passed=True, results=records,
                                  events=case_events, fallback_dispatch_gaps_seconds=gaps))
            print(json.dumps(dict(scenario=case['id'], passed=True, attempts=len(case_events)), ensure_ascii=False), flush=True)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=1)

    requests_found = sorted(directory.rglob('http/*/request.json'))
    replayed, injected = 0, 0
    for request in requests_found:
        receipt = read(request.with_name('receipt.json'))
        assert receipt['retries'] == receipt['redirects_followed'] == 0
        if receipt['ok']:
            assert sha(request.with_name('response.bin')) == receipt['response_sha256']
            replayed += 1
        else:
            assert receipt['error_type'] == 'ReadTimeout'
            injected += 1
    assert replayed == spec['expected_replayed_sdk_requests']
    assert injected == spec['expected_injected_timeout_requests']
    assert all(process.poll() is not None for process in processes)
    output = dict(
        status='PASS_V89_OFFLINE_PROCESS_DEADLINE_AND_AKSHARE_FAILOVER',
        registration_commit=commit, spec_sha256=sha(ROOT / protocol),
        finished_at=datetime.now(timezone.utc).isoformat(), scenarios=scenarios,
        real_children_spawned=len(processes), all_children_reaped=True,
        replayed_sdk_requests=replayed, injected_timeout_requests=injected,
        external_http_requests=0, live_provider_outage_observed=False,
        source_data_asof=spec['end'], new_current_context_days=0, new_signal_days=0,
        new_training_runs=0, new_account_replays=0, new_performance_samples=0,
        independent_factor_live_fallback_qualified=False, qualified_win_rate=None,
        model_promoted=False,
        evidence_sha256={str(p.relative_to(directory)): sha(p) for p in sorted(directory.rglob('*')) if p.is_file()})
    write_json(public / 'fault_injection.json', output)
    print(json.dumps({k: v for k, v in output.items() if k not in ('scenarios', 'evidence_sha256')}, ensure_ascii=False))


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--child':
        child(sys.argv[2], sys.argv[3])
    else:
        run(sys.argv[1])
