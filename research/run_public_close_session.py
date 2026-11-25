"""Run the registered four-model public closing capture for a trading date."""
import argparse
from datetime import datetime, time
from pathlib import Path
import subprocess
from time import sleep

import requests

from asr_context_audit_v88 import collect as collect_context, prepare as prepare_context, verify as verify_context
from asr_eastmoney_pairs_v78 import utcnow
from asr_forward_v53 import LOCAL, current_session
from research.audit_completed_session_batch import verify_capture
from research.capture_completed_session_batch import prepare as prepare_capture, run as capture
from research.collect_sse_daily_market_halts import collect as collect_market_halts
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


def run(day, wait=False, issuer_halt=None):
    if wait:
        wait_for_close(day)
    current_session(day, datetime.now(LOCAL))
    context = prepare_context(day)
    commit([context], f'Register {day} public market context')
    context_rel = str(context.relative_to(ROOT))
    collect_context(context_rel)
    result = verify_context(context_rel)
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
    capture_path = capture(raw_protocol)
    audit_protocol = registered.with_name('four_model_public_capture_audit.json')
    audit_rel = str(audit_protocol.relative_to(ROOT))
    report = f'reports_v3/asr_batch_current/{day}/audit'
    inputs = [raw_protocol, halt_rel, *halt_sources,
              'research/audit_completed_session_batch.py','asr_signal_audit_v87.py','asr_signal_audit_v146.py']
    spec = dict(day=day, registered_at=utcnow(), capture_protocol=raw_protocol,
                capture_protocol_sha256=sha(raw_protocol), capture_directory=str(capture_path.relative_to(ROOT)),
                report_directory=report)
    staged = [audit_protocol]
    if halt_evidence:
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
