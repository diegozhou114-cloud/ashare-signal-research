"""Apply exact record-date repairs using the existing frozen account replay."""
import socket
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from run_cash_conservation_v139 import ROOT, read, sha
from run_huatai_transfer_v186 import HuataiReplay, verified_event
import deferred_sleeve_v139 as sleeve
import run_shanghai_cash_batch_v183 as replay
import verify_issuer_cash_v190 as audit
from replay_verified_modern_cash import offline, verified_events


def check_overlay(protocol):
    spec=read(protocol)
    for file,digest in spec['frozen_sha256'].items():
        if sha(file)!=digest:
            raise ValueError('Changed record-date input: '+file)
    source=read(spec['source_terms'])
    prior=pd.read_csv(ROOT/source['prior_catalog'],dtype={'record_date':str})
    current=pd.read_csv(ROOT/spec['catalog'],dtype={'record_date':str})
    for event in source['accepted_events']:
        file=event['source_file']
        if sha(file)!=event['source_sha256']:
            raise ValueError('Changed PDF')
        doc=PdfReader(ROOT/file)
        for ref in [event['identity'], *event['date_spans']]:
            body=doc.pages[ref['page']-1].extract_text()
            assert body[ref['start']:ref['end']]==ref['quote']
        where=prior.symbol.eq(event['symbol']) & prior.ex_date.eq(event['ex_date'])
        assert where.sum()==1
        assert not bool(prior.loc[where,'record_date_primary_verified'].item())
        assert not bool(prior.loc[where,'record_date_primary_verified_v12'].item())
        prior.loc[where,'record_date']=event['record_date']
        prior.loc[where,'record_date_primary_verified']=True
    pd.testing.assert_frame_equal(current,prior)
    return spec,source['accepted_events']


def run(protocol):
    spec, dates=check_overlay(protocol)
    inherited=[event for path in spec['inherited_cash_sources'] for event in verified_events(path)]
    all_events=replay.audited_events() + [verified_event(), *inherited]
    base_classify=replay.classify

    def classify(*args):
        result, evidence=base_classify(*args)
        if result['net_return'] is not None:
            result['state']='RESOLVED_VERIFIED_RECORD_DATE'
        return result,evidence

    with (patch.object(replay,'new_events',return_value=dates),
          patch.object(replay,'audited_events',return_value=all_events),
          patch.object(replay,'classify',side_effect=classify),
          patch.object(sleeve,'PhysicalReplay',HuataiReplay)):
        replay.run(protocol)


def verify(protocol):
    check_overlay(protocol)
    audit.run(protocol)


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        {'run':run,'audit':verify}[sys.argv[1]](sys.argv[2])
