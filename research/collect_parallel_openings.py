"""Archive both opening sources concurrently, then run the registered audit."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta
import subprocess
import sys
from time import sleep

from asr_forward_v53 import LOCAL
from asr_signal_audit_v87 import path, read
from calendar_v3 import previous_session
from research import run_prospective_openings as openings
from run_cash_conservation_v139 import ROOT


TRANSIENT_ERRORS = ('NameResolutionError', 'ConnectTimeout', 'ReadTimeout',
                    'ConnectionResetError', 'RemoteDisconnected')
RETRY_DELAYS = (120, 900, 2700, 3600)


class OpeningSourcesUnavailable(RuntimeError):
    def __init__(self, day, failed, retryable):
        super().__init__(f'Opening sources unavailable for {day}: {failed}')
        self.retryable = retryable


def transient_failures(receipt, name, worker_error):
    if worker_error == 'TimeoutExpired':
        return not path(receipt).exists()
    if name == 'Tencent' and path(receipt).is_file():
        errors = [batch.get('error', '') for batch in read(receipt)['bad_batches']]
    else:
        log = path(receipt).with_name('worker.log')
        errors = [log.read_text(errors='replace')] if log.is_file() else []
    return bool(errors) and all(
        'ACCESS_RESTRICTED' not in error
        and any(kind in error for kind in TRANSIENT_ERRORS)
        for error in errors
    )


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
    retryable = {}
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
            retryable[name] = transient_failures(receipt, name, failed[name])
    if failed:
        raise OpeningSourcesUnavailable(day, failed, all(retryable.get(name, False) for name in failed))

    openings.collect(protocol, day)


def collect_with_retry(protocol, day):
    for delay in (*RETRY_DELAYS, None):
        try:
            return collect(protocol, day)
        except OpeningSourcesUnavailable as error:
            if not error.retryable or delay is None:
                raise
            now = datetime.now(LOCAL)
            retry_at = now + timedelta(seconds=delay)
            if time(11, 30) <= retry_at.time() < time(13, 1):
                retry_at = datetime.combine(now.date(), time(13, 1), LOCAL)
            if retry_at.date().isoformat() != day or retry_at.time() >= time(14, 50):
                raise
            print(f'{error}. Next attempt at {retry_at.isoformat()}', flush=True)
            while (remaining := (retry_at - datetime.now(LOCAL)).total_seconds()) > 0:
                sleep(min(remaining, 30))
            now = datetime.now(LOCAL)
            if now.date().isoformat() != day or now.time() >= time(14, 50):
                raise


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('protocol')
    cli.add_argument('day')
    cli.add_argument('--retry', action='store_true', help='Retry temporary connection failures in the same session')
    args = cli.parse_args()
    runner = collect_with_retry if args.retry else collect
    runner(args.protocol, args.day)
