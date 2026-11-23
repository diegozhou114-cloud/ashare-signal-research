"""Reapply printed dates and vetted cash payments in a single historical run."""
import socket
import sys
from unittest.mock import patch

import deferred_sleeve_v139 as sleeve
import run_shanghai_cash_batch_v183 as replay
from audit_verified_modern_cash_rounding import verify_claim
from replay_verified_modern_cash import offline, verified_events
from replay_verified_record_dates import check_overlay
from run_huatai_transfer_v186 import HuataiReplay, verified_event
import verify_issuer_cash_v190 as audit


def run(protocol):
    spec, changes = check_overlay(protocol)
    cash = verified_events(spec['new_cash_terms'])
    inherited = [event for path in spec['inherited_cash_sources'] for event in verified_events(path)]
    assert {event['event_id'] for event in cash} <= {event['event_id'] for event in changes}
    event_book = replay.audited_events() + [verified_event(), *inherited, *cash]
    initial = replay.classify

    def classify(*args):
        result, proof = initial(*args)
        if result['net_return'] is not None:
            result['state'] = 'RESOLVED_VERIFIED_DATE_AND_CASH'
        return result, proof

    with (patch.object(replay,'new_events',return_value=changes),
          patch.object(replay,'audited_events',return_value=event_book),
          patch.object(replay,'classify',side_effect=classify),
          patch.object(sleeve,'PhysicalReplay',HuataiReplay)):
        replay.run(protocol)


def verify(protocol):
    check_overlay(protocol)
    with patch.object(audit,'verify_claim',verify_claim):
        audit.run(protocol)


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        {'run':run,'audit':verify}[sys.argv[1]](sys.argv[2])
