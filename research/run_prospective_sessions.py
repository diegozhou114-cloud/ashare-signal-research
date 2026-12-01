"""Run consecutive prospective paper sessions using the audited market calendar."""
import argparse
from datetime import date, datetime, time
from time import sleep

from asr_forward_v53 import LOCAL
from asr_signal_audit_v87 import committed, path
from calendar_v3 import previous_session, sessions_2026
from research import run_prospective_openings as openings
from research.collect_parallel_openings import collect_with_retry
from research.run_public_close_session import run as collect_close


def wait_for_session_clock(day, target):
    deadline = datetime.combine(date.fromisoformat(day), target, LOCAL)
    print('Waiting for', deadline.isoformat(), flush=True)
    while (remaining := (deadline - datetime.now(LOCAL)).total_seconds()) > 0:
        sleep(min(remaining, 30))
    if datetime.now(LOCAL).date().isoformat() != day:
        raise ValueError(f'The current market date is past {day}')


def run_session(protocol, day):
    prior = previous_session(day).date().isoformat()
    wait_for_session_clock(day, time(9, 32))
    schedule = openings.plan(protocol, prior, day)
    opening = f'{openings.contract_root(day)}/prospective_open_pair_audit.json'
    if schedule['cohorts']:
        if path(opening).is_file():
            committed(opening)
        else:
            collect_with_retry(protocol, day)

    wait_for_session_clock(day, time(15, 10))
    closing = f'reports_v3/asr_batch_current/{day}/audit/verification.json'
    if path(closing).is_file():
        openings.close_inputs(day)
    else:
        collect_close(day)
    openings.finish(protocol, day)


def run(protocol, start, end):
    committed(protocol)
    if start < datetime.now(LOCAL).date().isoformat():
        raise ValueError('Start with the current or a future market session')
    sessions = sessions_2026(start, end).strftime('%Y-%m-%d').tolist()
    if not sessions:
        raise ValueError('There are no verified trading sessions in this range')
    for day in sessions:
        run_session(protocol, day)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    parser.add_argument('start')
    parser.add_argument('end')
    args = parser.parse_args()
    run(args.protocol, args.start, args.end)
