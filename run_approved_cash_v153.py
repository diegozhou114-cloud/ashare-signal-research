"""Add the verified Yunnan cash action to the historical settlement replay."""
import socket
import sys
from unittest.mock import patch

import pandas as pd

import deferred_sleeve_v139 as sleeve
import physical_replay_v139 as physical
import run_approved_cash_v143 as runner
from run_approved_cash_v149 import GreatWallCashLedger, new_events as great_wall_events, prior_events

SOURCE = 'reports_v3/asr_v152/yunnan_cash_audit_20261119/source_verification.json'
DIGEST = '07d4c40df1fb4ad593057056cf841b87769b7723952a0810e72d9a36d26a0e52'


def new_events():
    if runner.sha(SOURCE) != DIGEST:
        raise ValueError('Changed Yunnan source audit')
    report = runner.read(SOURCE)
    if report['status'] != 'PASS_V152_YUNNAN_NO_SHARE_CHANGE_AND_APPROVED_CASH_TERMS':
        raise ValueError('Yunnan cash source not verified')
    event, = report['accepted_events']
    for name, digest in ((event['source_file'],event['primary_sha256']),
        (event['capital_proof']['source_file'],event['capital_proof']['source_sha256'])):
        if runner.sha(name) != digest:
            raise ValueError('Changed Yunnan original source')
    return [event]


class YunnanCashLedger(GreatWallCashLedger):
    def __init__(self,capital,sessions,cash_events,mixed_events=()):
        cash_events,mixed_events = list(cash_events),list(mixed_events)
        if any(e['event_id'].startswith('v152_') for e in mixed_events):
            raise ValueError('Yunnan distribution has no share credit')
        event, = new_events()
        if any(e['event_id'].startswith('v152_') and e != event for e in cash_events):
            raise ValueError('Unregistered Yunnan cash action')
        super().__init__(capital,sessions,cash_events,mixed_events)
        if event in cash_events:
            ex = pd.Timestamp(event['ex_date'])
            if ex <= self.calendar[-1] and ex not in self.calendar:
                raise ValueError('Yunnan payment not covered by calendar')


def run(protocol):
    def offline(*args,**kwargs):
        raise AssertionError('Historical replay must stay offline')
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline),patch.object(physical,'SimulationLedger',YunnanCashLedger),
          patch.object(runner,'execute',sleeve.execute),patch.object(runner,'new_events',new_events),
          patch.object(runner,'audited_events',lambda:prior_events()+great_wall_events()+new_events())):
        runner.run(protocol)


if __name__=='__main__':
    run(sys.argv[1])
