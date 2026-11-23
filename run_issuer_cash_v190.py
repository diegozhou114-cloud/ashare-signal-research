"""Replay frozen cohorts with three issuer-verified modern cash actions."""
import socket
import sys
from unittest.mock import patch

from run_cash_conservation_v139 import read, sha
from run_huatai_transfer_v186 import HuataiReplay, verified_event
import run_shanghai_cash_batch_v183 as batch
import deferred_sleeve_v139 as sleeve

SOURCE_STATUS = 'PASS_THREE_ISSUER_CASH_TERMS_WITH_REVIEWED_CAPITAL_TABLES'


def verified_cash(protocol):
    spec = read(protocol)
    path = spec['source_terms']
    if sha(path) != spec['frozen_sha256'][path]:
        raise ValueError('Changed issuer review')
    source = read(path)
    if source['status'] != SOURCE_STATUS or len(source['accepted_events']) != 3:
        raise ValueError('Missing issuer review')
    events = source['accepted_events']
    for event in events:
        if (sha(event['source_file']) != event['primary_sha256'] or
                event['tax_regime'] != 'modern' or
                any(event[key] != '0' for key in ('bonus_per_share', 'transfer_per_share'))):
            raise ValueError('Unexpected implementation identity or distribution type')
    return events


def run(protocol):
    new = verified_cash(protocol)
    all_events = batch.audited_events() + [verified_event(), *new]
    inherited = batch.classify

    def classify(*args):
        result, proofs = inherited(*args)
        if result['net_return'] is not None:
            result['state'] = 'RESOLVED_V190_ISSUER_CASH'
        return result, proofs

    def offline(*args, **kwargs):
        raise AssertionError('Historical replay must be offline')

    with (patch.object(batch, 'new_events', return_value=new),
          patch.object(batch, 'audited_events', return_value=all_events),
          patch.object(batch, 'classify', side_effect=classify),
          patch.object(sleeve, 'PhysicalReplay', HuataiReplay),
          patch.object(socket.socket,'connect',offline),
          patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        batch.run(protocol)


if __name__ == '__main__':
    run(sys.argv[1])
