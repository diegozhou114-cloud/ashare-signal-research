"""Audit per-claim currency rounding and remaining registered lots."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import socket
import sys
from unittest.mock import patch

import pandas as pd

from check_cash_economics_v139 import rate
from replay_verified_modern_cash import offline
import verify_issuer_cash_v190 as audit


def money(amount):
    return amount.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)


def verify_claim(event, detail, claim):
    journal=detail['simulated_journal']
    symbol, record=event['symbol'], event['record_date']
    known={row['date'] for row in detail['equity'] if row['state']=='KNOWN_DIAGNOSTIC'}
    position_changes=defaultdict(int)
    acquisitions=[]
    for row in journal:
        if row.get('symbol')!=symbol or row['kind'] not in ('buy','sell') or row['date'] not in known:
            continue
        position_changes[row['date']]+=row['quantity'] if row['kind']=='buy' else -row['quantity']
        if row['kind']=='buy':
            acquisitions.append(row['date'])
    acquired,=acquisitions
    assert acquired<=record and claim['event']==event
    registered=sum(quantity for day,quantity in position_changes.items() if day<=record)
    assert registered==claim['original_qty']>0
    per_share=Decimal(event['cash_per_share'])
    amount=money(per_share*registered)
    assert Decimal(claim['gross'])==Decimal(claim['net_cash'])==amount and Decimal(claim['upfront_tax'])==0
    remaining,tax=registered,Decimal(0)
    for day,quantity in sorted(position_changes.items()):
        if day<=record:
            continue
        assert quantity<=0
        disposed=min(remaining,-quantity)
        tax+=money(per_share*disposed*rate(event,pd.Timestamp(acquired),pd.Timestamp(day)))
        remaining-=disposed
    assert claim['remaining_qty']==remaining>=0 and Decimal(claim['locked_tax'])==tax
    entries=[r for r in journal if r.get('event_id')==event['event_id']]
    debits=[r for r in entries if r['kind']=='SIMULATED_TAX_DEBIT']
    paid=-sum((Decimal(r['cash_delta']) for r in debits),Decimal(0))
    assert paid==Decimal(claim['tax_paid']) and 0<=paid<=tax
    credits=[r for r in entries if r['kind']=='cash_dividend']
    assert claim['paid']==(event['pay_date'] in known)
    assert [(r['date'],Decimal(r['cash_delta'])) for r in credits]==(
        [(event['pay_date'],amount)] if claim['paid'] else [])
    return dict(event_id=event['event_id'],qty=registered,paid=claim['paid'],cash_cny=str(amount),
                sold_qty=registered-remaining,tax_paid_cny=claim['tax_paid'])


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline),patch.object(audit,'verify_claim',verify_claim)):
        audit.run(sys.argv[1])
