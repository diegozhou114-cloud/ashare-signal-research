"""Offline new-policy coverage and raw-source adapter audit; no model outcomes."""
import ast
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import inspect
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd

import asr_four_model_forward_v120 as capture
import asr_signal_audit_v120 as auditor
import asr_signal_audit_v87 as old_auditor

ROOT = Path(__file__).resolve().parents[1]


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def run(protocol):
    spec = read(protocol); rules = capture.registry()
    assert subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path,digest in spec['frozen_sha256'].items(): assert sha(path) == digest,path
    tests = read(rules['test_output'])
    assert tests['status'] == 'PASS_V120_EIGHT_OFFLINE_INTEGRATION_TESTS' and tests['tests_run'] == 8
    assert tests['errors'] == tests['failures'] == tests['new_http_requests'] == tests['new_forward_signals'] == 0
    assert tests['protocol_sha256'] == sha(capture.REGISTRY)
    # Source/factor reconstruction is an exact copy of the independently frozen
    # auditor except for the one route block. Confirm no other changes crept in.
    source = inspect.getsource(old_auditor.live_source)
    a = source.index('    selected, rows, calls = None, None, 0')
    b = source.index('    raw, name = raw_pair(',a)
    expected = source[:a] + "    selected, rows, calls = routing(route, spec, vendor, evidence, unavailable, invalid_counts, generated)\n    require(saved['raw_provider'] == selected['provider'], 'Changed selected canonical source')\n" + source[b:]
    assert ast.dump(ast.parse(expected)) == ast.dump(ast.parse(inspect.getsource(auditor.live_source)))
    old_profile = read(spec['reference_profile']); signal = read(old_profile['signal'])
    assert old_profile['day'] == signal['signal_date'] == '2026-11-18'
    assert signal['signal_date'] < capture.EARLIEST_DAY
    sources = read(signal['sources_file'])
    assert len(sources) == signal['requested'] == 3052
    policy_rows, bar_inputs = [],{}
    for row in sources:
        assert row['ok']
        file = str(Path(row['bars']).relative_to(ROOT)); assert sha(file) == row['bars_sha256']
        bar_inputs[file] = row['bars_sha256']
        bars = pd.read_parquet(ROOT / file)
        assert bars.date.is_unique and bars.date.is_monotonic_increasing and bars.date.le(signal['signal_date']).all()
        policy_rows.append(dict(symbol=row['symbol'],rows=len(bars),has_required_session=signal['signal_date'] in set(bars.date),
            source_minimum_rows_met=len(bars) >= 1,model_minimum_rows_met=len(bars) >= 251))
    assert [r['symbol'] for r in policy_rows] == sorted(r['symbol'] for r in policy_rows)
    # Fixed first symbol and first short history; no ranks or returns in selection.
    selected = [sources[0],next(r for r in sources if r['rows'] < 251)]
    assert [r['symbol'] for r in selected] == spec['raw_reconstruction_symbols']
    raw_checks, evidence = [],{}
    original_read = auditor.read
    reference_dir = ROOT / old_profile['data_directory']
    for row in selected:
        symbol = row['symbol']; route_file = reference_dir / 'live/vendor' / symbol / 'route.json'
        original_route = original_read(route_file)
        assert len(original_route['attempts']) == 1 and original_route['selected_provider'] == 'akshare_eastmoney'
        worker = original_route['attempts'][0]
        bars = pd.read_parquet(worker['bars'])
        coverage = dict(accepted=True,rows=len(bars),minimum_rows=1,missing_required_sessions=[],absence_proves_suspension=False)
        synthetic_route = dict(original_route,start=old_profile['history_start'],end=old_profile['day'],required_sessions=[old_profile['day']],minimum_rows=1,
            attempts=[dict(provider=worker['provider'],worker=worker,accepted=True,coverage=coverage,
                           provider_elapsed_seconds=0.0,fallback_dispatch_gap_seconds=None)])
        evidence[str(route_file.relative_to(ROOT))] = sha(route_file)
        def read_route(file):
            return synthetic_route if Path(file).resolve() == route_file.resolve() else original_read(file)
        with patch.object(auditor,'read',side_effect=read_route):
            actual,name,calls = auditor.live_source(row,old_profile,reference_dir,evidence,{},
                {'akshare_eastmoney':0,'akshare_sina':0},old_auditor.stamp(signal['generated_at']))
        pd.testing.assert_frame_equal(actual,pd.read_parquet(row['bars']),check_exact=True)
        raw_checks.append(dict(symbol=symbol,rows=len(actual),original_http_receipts=calls,
            actual_prior_bytes_reconstructed=True,new_nested_route_is_synthetic=True,new_live_capture=False,
            source_minimum_rows_met=True,model_minimum_rows_met=len(actual) >= 251))
    before = datetime.now(timezone.utc)
    intraday_preparation_blocked = False
    # No attempt to use a past-day context or to reserve today's contract.
    if before.astimezone(old_auditor.LOCAL).time().isoformat() < '15:10:00':
        day = before.astimezone(old_auditor.LOCAL).date().isoformat()
        try: capture.prepare(day,'not-read-before-close',0)
        except ValueError as error:
            assert 'after 15:10' in str(error); intraday_preparation_blocked = True
    previous = read(spec['previous_continuation'])
    inherited = {}
    for group in ('artifact_sha256','source_binding_input_sha256','protected_code_sha256'):
        for path,digest in previous[group].items(): assert sha(path) == digest,path
        inherited[group] = len(previous[group])
    assert sha('research/macos_sim_probe.swift') == previous['unrelated_swift_sha256']
    statuses = subprocess.check_output(['git','diff','--name-status',spec['all_additions_base'],'HEAD'],cwd=ROOT,text=True).splitlines()
    assert all(s.startswith('A\t') for s in statuses)
    subprocess.run(['git','diff','--check',spec['previous_archive'],'HEAD','--',*spec['whitespace_paths']],cwd=ROOT,check=True,capture_output=True)
    output = ROOT / spec['offline_audit_output']
    report = dict(status='PASS_V120_SESSION_FAILOVER_FORWARD_ADAPTER_OFFLINE_READINESS',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),registry_sha256=sha(capture.REGISTRY),
        auditor_sha256=sha(__file__),tests_passed=8,prior_source_identities_checked=len(policy_rows),
        required_session_present=sum(r['has_required_session'] for r in policy_rows),
        missing_session_symbols=[r['symbol'] for r in policy_rows if not r['has_required_session']],
        short_history_symbols=sum(not r['model_minimum_rows_met'] for r in policy_rows),
        prior_source_policy_census_only=True,prior_capture_not_rerun=True,old_signals_not_reclassified=True,
        independently_rebuilt_raw_sources=raw_checks,original_evidence_sha256=evidence,bar_input_sha256=bar_inputs,
        factor_canonical_auditor_exact_copy_except_route=True,intraday_preparation_blocked=intraday_preparation_blocked,
        inherited_groups_verified=inherited,all_additions_since_base=True,unrelated_swift_unchanged=True,
        new_http_requests=0,new_forward_signals=0,new_training_runs=0,new_account_replays=0,new_unseen_return_samples=0,
        independent_live_factor_fallback_qualified=False,actual_new_day_signal_audited=False,
        qualified_win_rate=None,model_promoted=False,whole_history_net_metrics=None)
    with output.open('x') as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')
    print({k:v for k,v in report.items() if k not in ('original_evidence_sha256','bar_input_sha256')})


if __name__ == '__main__':
    def offline(*a,**k): raise AssertionError('Readiness audit is offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline): run(sys.argv[1])
