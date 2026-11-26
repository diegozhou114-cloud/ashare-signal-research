"""Archive both opening sources concurrently, then run the registered audit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time
import subprocess
import sys

from asr_forward_v53 import LOCAL
from asr_signal_audit_v87 import path, read
from calendar_v3 import previous_session
from research import run_prospective_openings as openings
from run_cash_conservation_v139 import ROOT


def collect(protocol, day):
    now = datetime.now(LOCAL)
    if now.date().isoformat() != day or not time(9, 30) < now.time() < time(15):
        raise ValueError('Opening sources require the current active trading session')
    previous = previous_session(day).date().isoformat()
    plan = openings.plan(protocol, previous, day)
    if not plan['cohorts']:
        return

    source_root = f'data_research/asr_forward_opening/{day}/prospective'

    def tencent_ready(result):
        return result['day'] == day and result['active_benchmark'] and not result['bad_batches']

    def sina_ready(result):
        return result['day'] == day and result['ok']

    tencent, attempt = openings.current_capture(source_root+'/tencent', 'result.json', tencent_ready)
    market, _ = openings.current_capture(source_root+'/market_snapshot', 'sina/result.json', sina_ready)
    suffix = '' if attempt == 1 else f'_{attempt}'
    contract = f'{openings.contract_root(day)}/prospective_tencent_opening{suffix}.json'
    sources = [protocol, plan['previous_audit'], plan['prior_inventory'], plan['prior_manifest'],
               plan['prior_capture_contract'], *[row['signal'] for row in plan['cohorts']],
               'research/collect_public_tencent_openings.py']
    path(contract).parent.mkdir(parents=True, exist_ok=True)
    openings.register_once(contract, dict(day=day, previous_audit=plan['previous_audit'], data_directory=tencent),
                           sources, f'Register {day} prospective opening quotes')

    jobs = {
        'Tencent': (tencent+'/result.json', tencent_ready,
                    ['research.collect_public_tencent_openings', contract]),
        'Sina': (market+'/sina/result.json', sina_ready,
                 ['research.collect_public_market_snapshot', market, '--provider', 'sina']),
    }
    failed = {}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        pending = {
            name: pool.submit(subprocess.run, [sys.executable, '-m', *command],
                              cwd=ROOT, check=True, timeout=480)
            for name, (receipt, _, command) in jobs.items() if not path(receipt).is_file()
        }
        for name, worker in pending.items():
            try:
                worker.result()
            except (OSError, subprocess.SubprocessError) as error:
                failed[name] = type(error).__name__

    for name, (receipt, ready, _) in jobs.items():
        if not path(receipt).is_file() or not ready(read(receipt)):
            failed.setdefault(name, 'incomplete capture')
    if failed:
        raise RuntimeError(f'Opening sources unavailable for {day}: {failed}')

    openings.collect(protocol, day)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('protocol')
    cli.add_argument('day')
    args = cli.parse_args()
    collect(args.protocol, args.day)
