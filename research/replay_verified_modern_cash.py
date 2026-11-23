"""Run and audit modern pure-cash repairs in the established v190 replay schema."""
import socket
import sys
from unittest.mock import patch

from pypdf import PdfReader

from run_cash_conservation_v139 import ROOT, read, sha
from run_huatai_transfer_v186 import HuataiReplay, verified_event
import deferred_sleeve_v139 as sleeve
import run_shanghai_cash_batch_v183 as replay
import verify_issuer_cash_v190 as audit


def verified_events(path):
    events=read(path)['accepted_events']
    for event in events:
        assert event['tax_regime']=='modern' and event['primary_verified'] is True
        assert event['bonus_per_share']==event['transfer_per_share']=='0'
        assert sha(event['source_file'])==event['primary_sha256']
        for ref in event['field_evidence'].values():
            assert sha(ref['source_file'])==ref['source_sha256']
            body=PdfReader(ROOT/ref['source_file']).pages[ref['page']-1].extract_text()
            assert body[ref['start']:ref['end']]==ref['quote']
    return events


def run(protocol):
    spec=read(protocol)
    new=verified_events(spec['source_terms'])
    prior=[event for path in spec['inherited_cash_sources'] for event in verified_events(path)]
    events=replay.audited_events() + [verified_event(), *prior, *new]
    base_classify=replay.classify

    def classify(*args):
        result, evidence=base_classify(*args)
        if result['net_return'] is not None:
            result['state']='RESOLVED_VERIFIED_MODERN_CASH'
        return result, evidence

    with (patch.object(replay,'new_events',return_value=new),
          patch.object(replay,'audited_events',return_value=events),
          patch.object(replay,'classify',side_effect=classify),
          patch.object(sleeve,'PhysicalReplay',HuataiReplay)):
        replay.run(protocol)


def offline(*args,**kwargs):
    raise AssertionError('Historical repair must be offline')


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        {'run':run,'audit':audit.run}[sys.argv[1]](sys.argv[2])
