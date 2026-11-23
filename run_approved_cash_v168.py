"""Add the source-verified Xingfa cash event to the existing settlement engine."""
import socket
import sys
from unittest.mock import patch

import pandas as pd

import deferred_sleeve_v139 as sleeve
import physical_replay_v139 as physical
import run_approved_cash_v143 as runner
import run_entitlement_replay_v161 as prior

SOURCE = 'reports_v3/asr_v167/xingfa_cash_audit_20261119/source_verification.json'
AUDIT_SHA = '594b597585228898cdf94f35fefddf08c69d021903aef3503f99de652d415ec1'


def new_events():
    if runner.sha(SOURCE) != AUDIT_SHA:
        raise ValueError('Changed Xingfa cash source audit')
    report = runner.read(SOURCE)
    if report['status'] != 'PASS_V167_XINGFA_CLOSED_CAPITAL_AND_APPROVED_CASH':
        raise ValueError('Unverified Xingfa terms')
    event, = report['accepted_events']
    capital = event['capital_proof']
    for path, digest in ((event['source_file'], event['primary_sha256']),
                         (capital['source_file'], capital['source_sha256'])):
        if runner.sha(path) != digest:
            raise ValueError('Changed original Xingfa evidence')
    return [event]


class XingfaLedger(prior.CombinedLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events, mixed_events = list(cash_events), list(mixed_events)
        event, = new_events()
        if any(e['event_id'].startswith('v167_') for e in mixed_events):
            raise ValueError('Xingfa evidence supports only a cash event')
        if any(e['event_id'].startswith('v167_') and e != event for e in cash_events):
            raise ValueError('Xingfa cash event does not match audited terms')
        super().__init__(capital,sessions,cash_events,mixed_events)
        if event in cash_events:
            for key in ('ex_date','pay_date'):
                day = pd.Timestamp(event[key])
                if day <= self.calendar[-1] and day not in self.calendar:
                    raise ValueError('Xingfa cash event outside verified calendar')


def audit_events():
    ledger = prior.prior_ledger
    return (ledger.prior_events() + ledger.great_wall_events() + ledger.new_events()
            + prior.jiajia_events() + prior.tongfang_cash() + new_events())


def run(protocol):
    def offline(*args, **kwargs):
        raise AssertionError('Historical replay must stay offline')
    with (patch.object(socket.socket,'connect',offline), patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline), patch.object(physical,'SimulationLedger',XingfaLedger),
          patch.object(runner,'execute',sleeve.execute), patch.object(runner,'new_events',new_events),
          patch.object(runner,'audited_events',audit_events)):
        runner.run(protocol)


if __name__=='__main__':
    run(sys.argv[1])
