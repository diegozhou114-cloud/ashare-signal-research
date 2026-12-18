"""Run the registered four-model public closing capture for a trading date."""
import argparse
from datetime import datetime, time
from pathlib import Path
import subprocess
from time import sleep
from unittest.mock import patch

import requests

import asr_context_audit_v88 as context_audit
from asr_context_audit_v88 import collect as collect_context, prepare as prepare_context, verify as verify_context
from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_v53 import LOCAL, current_session
from asr_signal_audit_v87 import path
from research.audit_completed_session_batch import verify_capture
from research.capture_completed_session_batch import prepare as prepare_capture, run as capture
from research.collect_sse_daily_market_halts import collect as collect_market_halts
from research.collect_sse_opening_halts import collect as collect_opening_halts
from research.verify_daily_issuer_halt import collect as collect_vendor_halts
from run_cash_conservation_v139 import ROOT, read, sha, write


def commit(files, message):
    files = [str(Path(file).resolve().relative_to(ROOT)) for file in files]
    command = ['git', 'add', '--', *files]
    subprocess.run(command, cwd=ROOT, check=True)
    subprocess.run(['git','commit','--only','-m',message,'--',*files], cwd=ROOT, check=True)


def wait_for_close(day):
    deadline = datetime.combine(datetime.fromisoformat(day).date(), time(15, 10), LOCAL)
    if datetime.now(LOCAL).date().isoformat() != day:
        raise ValueError('Only the current local market session can be observed')
    print('Waiting for the published closing-data window', deadline.isoformat(), flush=True)
    while (remaining := (deadline - datetime.now(LOCAL)).total_seconds()) > 0:
        sleep(min(remaining, 30))


def retry_transient_capture(raw_protocol, capture_path):
    manifest = read(capture_path / 'manifest.json')
    raw_root = path(read(raw_protocol)['data_directory'])
    if capture_path != raw_root or manifest['source_complete']:
        return capture_path
    missing = [row for row in manifest['records'] if not row['ok']]
    if not any(row.get('reason') == 'ALL_RAW_PROVIDERS_FAILED' for row in missing):
        return capture_path

    transient = {'ConnectionError', 'ConnectTimeout', 'ReadTimeout', 'Timeout', 'HARD_DEADLINE'}
    failures = set()
    for row in missing:
        vendor = raw_root / 'vendor' / row['symbol']
        route = vendor / 'route.json'
        if route.exists():
            failures.update(item.get('worker', {}).get('error_type') for item in read(route)['attempts'])
        fallback = vendor / 'raw_fallback.json'
        if fallback.exists():
            failures.add(read(fallback).get('worker', {}).get('error_type'))
    if failures.isdisjoint(transient) or 'AccessRestricted' in failures or 'PermissionError' in failures:
        return capture_path
    for receipt in raw_root.glob('tickflow/*/result.json'):
        if read(receipt).get('http_status') in (401, 403, 407, 429, 451):
            return capture_path
    if any('AccessRestricted' in str(row.get('error', '')) for row in missing):
        return capture_path
    output = raw_root.with_name(raw_root.name + '_resume')
    print(f"Retrying the same session with {manifest['completed']} verified tables to reuse", flush=True)
    return capture(raw_protocol, previous=str(raw_root), output=str(output))


def retry_context(day, number):
    directory, report, protocol = context_audit.paths(day)
    suffix = f'_retry{number}'
    retry_paths = (directory.with_name(day + suffix), report.with_name(day + suffix),
                   protocol.with_name(protocol.stem + suffix + protocol.suffix))
    with patch.object(context_audit, 'paths', return_value=retry_paths):
        attempt = prepare_context(day)
        commit([attempt], f'Register {day} closing context retry')
        relative = str(attempt.relative_to(ROOT))
        collect_context(relative)
        return relative, verify_context(relative)


def run(day, wait=False, issuer_halt=None):
    if wait:
        wait_for_close(day)
    current_session(day, datetime.now(LOCAL))
    _, _, context = context_audit.paths(day)
    context_rel = str(context.relative_to(ROOT))
    if not context.exists():
        context = prepare_context(day)
        commit([context], f'Register {day} public market context')
        collect_context(context_rel)
    try:
        result = verify_context(context_rel)
    except ValueError:
        spec = read(context_rel)
        summary = read(ROOT/spec['report_directory']/'summary.json')
        jobs = {row['job']:row for row in summary['results']}
        roster_ready = all(jobs.get(name, {}).get('ok') for name in ('sse','szse','risk','clocks'))
        benchmark_ready = any(jobs.get(name, {}).get('ok') for name in ('benchmark_eastmoney','benchmark_sina'))
        if summary['spec_sha256'] != sha(context_rel) or (roster_ready and benchmark_ready):
            raise
        transient = {'ConnectionError', 'ConnectTimeout', 'ReadTimeout', 'Timeout', 'HARD_DEADLINE'}
        if any(row.get('error_type') in transient for row in jobs.values()):
            for number in (1, 2, 3):
                if context.with_name(f'current_context_v88_retry{number}.json').exists():
                    continue
                try:
                    retry_rel, result = retry_context(day, number)
                except (OSError, ValueError) as error:
                    print('Closing context retry failed:', str(error), flush=True)
                else:
                    return seal_and_capture(day, retry_rel, result, issuer_halt)
        from research.recover_same_day_close_context import recover

        attempts = [context, *sorted(context.parent.glob('current_context_v88_retry*.json'))]
        recovered = recover(day, [file.relative_to(ROOT) for file in attempts], commit)
        if recovered:
            retry_rel, result = recovered
            return seal_and_capture(day, retry_rel, result, issuer_halt)
        from research.recover_public_close_context import recover_from_failed_context, use_recovered_context

        context_rel, result = recover_from_failed_context(context_rel)
        with use_recovered_context(context_rel):
            return seal_and_capture(day, context_rel, result, issuer_halt)
    return seal_and_capture(day, context_rel, result, issuer_halt)


def seal_and_capture(day, context_rel, result, issuer_halt):
    context_data = read(result)
    commit([result, result.with_name('summary.json'), ROOT / context_data['current_universe']],
           f'Seal {day} public roster, benchmark and risk inputs')
    registered = prepare_capture(context_rel)
    raw_protocol = str(registered.relative_to(ROOT))
    halt_protocol = registered.with_name('market_sse_halts.json')
    halt_rel = str(halt_protocol.relative_to(ROOT))
    halt_report = f'reports_v3/asr_batch_status/{day}/official_market_halts.json'
    halt_sources = ['research/collect_sse_daily_market_halts.py','research/collect_sse_stock_suspensions.py']
    write(halt_protocol, dict(day=day, registered_at=utcnow(), maximum_pages=8,
          data_directory=f'data_research/asr_batch_status/{day}/official_market',
          report=halt_report, frozen_sha256={file:sha(file) for file in halt_sources}))
    commit([registered,halt_protocol], f'Register {day} raw capture and official whole-market halt query')
    halt_evidence = None
    try:
        collect_market_halts(halt_rel)
        halt_evidence = dict(protocol=halt_rel, report=halt_report)
    except (OSError, ValueError, KeyError, requests.RequestException) as error:
        print('Official halt directory unavailable:', str(error), flush=True)
    initial_capture = capture(raw_protocol)
    capture_path = retry_transient_capture(raw_protocol, initial_capture)
    seal_ranking(day, raw_protocol, halt_rel, halt_evidence, initial_capture, capture_path, issuer_halt)


def seal_ranking(day, raw_protocol, halt_rel, halt_evidence, initial_capture, capture_path, issuer_halt=None):
    registered = path(raw_protocol)
    halt_sources = ['research/collect_sse_daily_market_halts.py','research/collect_sse_stock_suspensions.py']
    audit_protocol = registered.with_name('four_model_public_capture_audit.json')
    audit_rel = str(audit_protocol.relative_to(ROOT))
    report = f'reports_v3/asr_batch_current/{day}/audit'
    inputs = [raw_protocol, halt_rel, *halt_sources,
              'research/audit_completed_session_batch.py','asr_signal_audit_v87.py','asr_signal_audit_v146.py']
    spec = dict(day=day, registered_at=utcnow(), capture_protocol=raw_protocol,
                capture_protocol_sha256=sha(raw_protocol), capture_directory=str(capture_path.relative_to(ROOT)),
                report_directory=report)
    if capture_path != initial_capture:
        spec['initial_capture_manifest'] = str((initial_capture / 'manifest.json').relative_to(ROOT))
        inputs.append(spec['initial_capture_manifest'])
    staged = [audit_protocol]
    if halt_evidence:
        halt_report = halt_evidence['report']
        spec['market_halts'] = halt_evidence
        inputs.append(halt_report)
        staged.append(ROOT / halt_report)
    if issuer_halt:
        try:
            issuer_receipt = collect_vendor_halts(day,f'data_research/asr_batch_status/{day}/vendor_market')
            rel = str(issuer_receipt.relative_to(ROOT))
            spec['issuer_day_halt'] = dict(protocol=issuer_halt,market_receipt=rel)
            inputs.extend([issuer_halt,rel,'research/verify_daily_issuer_halt.py'])
        except (OSError, ValueError, KeyError, requests.RequestException) as error:
            print('Issuer halt corroboration unavailable:', str(error), flush=True)
    if halt_evidence:
        manifest = read(capture_path / 'manifest.json')
        proofs, evidence = collect_opening_halts(
            day, read(raw_protocol)['registered_at'], read(halt_report)['rows'],
            {row['symbol'] for row in manifest['records'] if not row['ok']},
            f'data_research/asr_batch_status/{day}')
        if proofs:
            spec['sse_opening_halts'] = proofs
            inputs.extend([*evidence, 'research/collect_sse_opening_halts.py',
                           'research/verify_sse_opening_halt.py', 'research/verify_daily_issuer_halt.py'])
    spec['frozen_sha256'] = {file:sha(file) for file in inputs}
    write(audit_protocol, spec)
    commit(staged, f'Register {day} independent closing capture audit')
    verify_capture(raw_protocol, spec, spec['capture_directory'], report)
    report_path = ROOT / report / 'verification.json'
    receipt = read(report_path)
    if receipt['status'] != 'SEALED_FOUR_MODEL_BATCH_RANKINGS':
        raise ValueError(f'Closing capture needs more source evidence for {len(receipt["unknown"])} identities')
    commit([report_path, report_path.with_name('source_hashes.json'),
            *[ROOT / item['file'] for item in receipt['rankings'].values()]],
           f'Seal {day} independently audited local four-model ranking')
    print(audit_rel, str(report_path.relative_to(ROOT)), flush=True)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('day')
    cli.add_argument('--wait', action='store_true')
    cli.add_argument('--issuer-halt')
    arguments = cli.parse_args()
    run(arguments.day, arguments.wait, arguments.issuer_halt)
