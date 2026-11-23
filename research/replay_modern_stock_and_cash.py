"""Replay independently sourced modern cash and stock-premium transfer terms."""
import socket
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

import deferred_sleeve_v139 as sleeve
import run_huatai_transfer_v186 as huatai
import run_shanghai_cash_batch_v183 as replay
from asr_bulk_entry_v104a import batch_classify as classify_buys
from asr_inherited_pauses_v96 import classify as classify_sells, pause_on
from classify_exchange_closed_pauses import verify_source as exchange_pauses
from classify_exchange_full_day_pauses import verify_source as one_day_exchange
from classify_verified_resumptions import verify_source as issuer_pauses
from replay_verified_modern_cash import offline, verified_events
from run_cash_conservation_v139 import ROOT, read, sha


class ModernStockCashLedger(huatai.HuataiTransferLedger):
    approved = ()

    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        cash_events,mixed_events=list(cash_events),list(mixed_events)
        marked=[e for e in mixed_events if e['event_id'].startswith('v245_')]
        if any(e not in self.approved for e in marked) or any(e['event_id'].startswith('v245_') for e in cash_events):
            raise ValueError('Unverified modern mixed-event payload')
        inherited=[e for e in mixed_events if not e['event_id'].startswith('v245_')]
        super().__init__(capital,sessions,cash_events,inherited)
        self.events.extend(marked)
        if len({(e['symbol'],e['record_date'],e['ex_date']) for e in self.events})!=len(self.events):
            raise ValueError('Duplicate corporate action')
        for event in marked:
            days=[pd.Timestamp(event[field]) for field in
                  ('record_date','ex_date','issuer_listing_date','first_trading_date')]
            if any(day not in self.calendar for day in days):
                raise ValueError('Missing registered ex, listing or eligible trading session')
            position=[self.calendar.get_loc(day) for day in days]
            if not (position[0]+1==position[1]<=position[2] and position[2]+1==position[3]):
                raise ValueError('Changed registered share clocks')


def proof_events(path):
    source=read(path)
    assert source['status']=='PASS_IMPLEMENTED_CASH_AND_SHARE_TRANSFER_WITH_STOCK_PREMIUM_PROOF'
    events=source['accepted_events']
    for event in events:
        assert sha(event['source_file'])==event['primary_sha256']
        tax=event['transfer_premium_tax_rule']
        assert sha(tax['source_file'])==tax['source_sha256']
        for ref in event['field_evidence'].values():
            assert sha(ref['source_file'])==ref['source_sha256']
            raw=PdfReader(ROOT/ref['source_file']).pages[ref['page']-1].extract_text()
            assert raw[ref['start']:ref['end']]==ref['quote']
    return events


def run(protocol):
    spec=read(protocol)
    new=proof_events(spec['source_terms'])
    inherited=[event for path in spec['inherited_cash_sources'] for event in verified_events(path)]
    all_events=replay.audited_events()+[huatai.verified_event(),*inherited,*new]
    pauses=[]
    for kind,run_review in (('issuer',issuer_pauses),('exchange_full_day',one_day_exchange),
                            ('exchange_closed',exchange_pauses)):
        for path in spec['verified_pause_protocols'][kind]:
            facts,_=run_review(read(path))
            pauses.extend(facts)
    base_classify=replay.classify

    def classify(detail,buy_facts,sell_facts,interval,old_pauses,calendar):
        result,proof=base_classify(detail,buy_facts,sell_facts,interval,old_pauses,calendar)
        eligible={}
        for unknown in result['unknown_execution_inputs']:
            day,symbol=unknown['date'],unknown['symbol']
            fact=pause_on(pauses,symbol,day)
            if fact and unknown['reason'] in ('ENTRY_BAR_MISSING','MISSING_CURRENT_BAR'):
                eligible[symbol,day]=dict(symbol=symbol,exact_opening_date=day,fact_id=fact['fact_id'])
        result,buy=classify_buys(dict(detail,result=result),list(eligible.values()))
        result,sell=classify_sells(dict(detail,result=result),pauses,calendar)
        if result['net_return'] is not None:
            result['state']='RESOLVED_V245_VERIFIED_MODERN_STOCK_AND_CASH'
        proof['later_verified_opening_pauses']=buy+sell
        return result,proof

    with (patch.object(ModernStockCashLedger,'approved',tuple(new)),
          patch.object(huatai,'HuataiTransferLedger',ModernStockCashLedger),
          patch.object(sleeve,'PhysicalReplay',huatai.HuataiReplay),
          patch.object(replay,'new_events',return_value=new),
          patch.object(replay,'audited_events',return_value=all_events),
          patch.object(replay,'classify',side_effect=classify)):
        replay.run(protocol)


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        run(sys.argv[1])
