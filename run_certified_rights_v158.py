"""Replay the source-audited JiaJia transfer using the existing short-hold ledger."""
import socket
import sys
from unittest.mock import patch

import pandas as pd

import deferred_sleeve_v139 as sleeve
import physical_replay_v139 as physical
import run_approved_cash_v143 as runner
import run_approved_cash_v153 as parent

SOURCE = 'reports_v3/asr_v157/jiajia_rights_audit_20261119/source_verification.json'
DIGEST = '887370538128537e429c9581f839e74cca8ef1220d6f032912aa3031db66b75e'


def new_events():
    if runner.sha(SOURCE) != DIGEST:
        raise ValueError('Changed JiaJia source review')
    audit = runner.read(SOURCE)
    if audit['status'] != 'PASS_V157_JIAJIA_TRANSFER_AND_LEGACY_CASH_TERMS':
        raise ValueError('Incomplete JiaJia source evidence')
    event, = audit['accepted_events']
    if runner.sha(event['source_file']) != event['primary_sha256']:
        raise ValueError('Changed JiaJia implementation original')
    return [event]


class RightsLedger(parent.YunnanCashLedger):
    def __init__(self,capital,sessions,cash_events,mixed_events=()):
        event, = new_events()
        cash_events,mixed_events = list(cash_events),list(mixed_events)
        if any(e['event_id'].startswith('v157_') for e in cash_events):
            raise ValueError('Transfer requires the share-credit path')
        selected = [e for e in mixed_events if e['event_id'].startswith('v157_')]
        earlier_mixed = [e for e in mixed_events if not e['event_id'].startswith('v157_')]
        if selected not in ([],[event]):
            raise ValueError('Only one exact authorized mixed event may be replayed')
        super().__init__(capital,sessions,cash_events,earlier_mixed)
        if selected:
            identity = (event['symbol'],event['record_date'],event['ex_date'])
            if any((e['symbol'],e['record_date'],e['ex_date'])==identity for e in self.events):
                raise ValueError('Duplicate issue action')
            for field in ('record_date','ex_date'):
                day = pd.Timestamp(event[field])
                if day < self.calendar[0] or (day <= self.calendar[-1] and day not in self.calendar):
                    raise ValueError('Missing JiaJia settlement calendar session')
            self.events.append(event)


def run(protocol):
    def offline(*args,**kwargs):
        raise AssertionError('Historical replay must stay offline')
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline),patch.object(physical,'SimulationLedger',RightsLedger),
          patch.object(runner,'execute',sleeve.execute),patch.object(runner,'new_events',new_events),
          patch.object(runner,'audited_events',lambda:parent.prior_events()+parent.great_wall_events()+parent.new_events()+new_events())):
        runner.run(protocol)


if __name__=='__main__':
    run(sys.argv[1])
