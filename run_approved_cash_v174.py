"""Add the source-verified Wanze cash event to the existing settlement engine."""
import socket
import sys
from unittest.mock import patch

import pandas as pd

import deferred_sleeve_v139 as sleeve
import physical_replay_v139 as physical
import run_approved_cash_v143 as runner
import run_approved_cash_v168 as prior

SOURCE = 'reports_v3/asr_v173/wanze_cash_audit_20261119/source_verification.json'
AUDIT_SHA = '0b5efa6d2354fa9207bebe59dfeaad1a32b23e0e4911dcb76c575ebe600b5176'


def new_events():
    if runner.sha(SOURCE) != AUDIT_SHA:
        raise ValueError('Changed Wanze cash source audit')
    report = runner.read(SOURCE)
    if report['status'] != 'PASS_V173_WANZE_APPROVED_LITERAL_ZERO_AND_MODERN_CASH':
        raise ValueError('Unverified Wanze terms')
    event, = report['accepted_events']
    if runner.sha(event['source_file']) != event['primary_sha256']:
        raise ValueError('Changed Wanze implementation original')
    return [event]


class WanzeLedger(prior.XingfaLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events, mixed_events = list(cash_events), list(mixed_events)
        event, = new_events()
        if any(e['event_id'].startswith('v173_') for e in mixed_events):
            raise ValueError('Wanze evidence supports only a cash event')
        if any(e['event_id'].startswith('v173_') and e != event for e in cash_events):
            raise ValueError('Wanze cash event does not match audited terms')
        super().__init__(capital,sessions,cash_events,mixed_events)
        if event in cash_events:
            for key in ('ex_date','pay_date'):
                day = pd.Timestamp(event[key])
                if day <= self.calendar[-1] and day not in self.calendar:
                    raise ValueError('Wanze cash event outside verified calendar')


def audit_events():
    return prior.audit_events() + new_events()


def run(protocol):
    def offline(*args, **kwargs):
        raise AssertionError('Historical replay must stay offline')
    with (patch.object(socket.socket,'connect',offline), patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline), patch.object(physical,'SimulationLedger',WanzeLedger),
          patch.object(runner,'execute',sleeve.execute), patch.object(runner,'new_events',new_events),
          patch.object(runner,'audited_events',audit_events)):
        runner.run(protocol)


if __name__=='__main__':
    run(sys.argv[1])
