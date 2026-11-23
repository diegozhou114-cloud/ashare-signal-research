"""Apply reviewed Great Wall cash terms through the frozen approved-cash replay."""
import socket
import sys
from unittest.mock import patch

import pandas as pd

import deferred_sleeve_v139 as sleeve
import physical_replay_v139 as physical
import run_approved_cash_v143 as runner
from derived_rights_settlement_v143 import DerivedRightsLedger as PriorLedger
from derived_rights_settlement_v143 import audited_events as prior_events

SOURCE = 'reports_v3/asr_v148/great_wall_cash_audit_20261119/source_verification.json'
DIGEST = '56dfd9954dafe98a0ea8f89b661821201c56d3c64c12228ef5152d0d815a8cd4'


def new_events():
    audit = runner.read(SOURCE)
    if runner.sha(SOURCE) != DIGEST or audit['status'] != 'PASS_V148_CLOSED_SHARE_MOVEMENT_AND_CASH_TERMS':
        raise ValueError('Changed audited Great Wall source')
    event, = audit['accepted_events']
    for name, digest in [(event['source_file'], event['primary_sha256']),
        (event['capital_proof']['source_file'],event['capital_proof']['source_sha256'])]:
        if runner.sha(name) != digest:
            raise ValueError('Changed Great Wall issuer original')
    return [event]


class GreatWallCashLedger(PriorLedger):
    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events, mixed_events = list(cash_events), list(mixed_events)
        if any(e['event_id'].startswith('v148_') for e in mixed_events):
            raise ValueError('Reviewed pure cash cannot use the share credit path')
        accepted, = new_events()
        for e in cash_events:
            if e['event_id'].startswith('v148_') and e != accepted:
                raise ValueError('Unregistered issuer terms')
        super().__init__(capital,sessions,cash_events,mixed_events)
        if accepted in cash_events:
            for name in ('ex_date','pay_date'):
                day = pd.Timestamp(accepted[name])
                if day < self.calendar[0] or (day <= self.calendar[-1] and day not in self.calendar):
                    raise ValueError('Missing issuer ex/payment session')


def run(protocol):
    def offline(*args,**kwargs):
        raise AssertionError('Historical replay must stay offline')
    with (patch.object(socket.socket,'connect',offline), patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline), patch.object(physical,'SimulationLedger',GreatWallCashLedger),
          patch.object(runner,'execute',sleeve.execute), patch.object(runner,'new_events',new_events),
          patch.object(runner,'audited_events',lambda:prior_events()+new_events())):
        runner.run(protocol)


if __name__=='__main__':
    run(sys.argv[1])
