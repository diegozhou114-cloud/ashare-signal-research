"""Reconcile printed per-share tax amounts to rate-based cents on observed lots."""
import socket
import sys
from decimal import Decimal
from unittest.mock import patch

import pandas as pd

import audit_verified_modern_cash_rounding as rounded
import verify_issuer_cash_v190 as audit
from replay_verified_modern_cash import offline


def verify_claim(event, detail, claim):
    result=rounded.verify_claim(event,detail,claim)
    printed=event.get('printed_tax_coefficients_check')
    if not printed:
        return result
    acquired,=(pd.Timestamp(row['date']) for row in detail['simulated_journal']
              if row['kind']=='buy' and row.get('symbol')==event['symbol'])
    known={row['date'] for row in detail['equity'] if row['state']=='KNOWN_DIAGNOSTIC'}
    gross=Decimal(event['cash_per_share'])
    checked=[]
    for row in detail['simulated_journal']:
        if (row['kind']!='sell' or row.get('symbol')!=event['symbol']
                or row['date'] not in known or row['date']<=event['record_date']):
            continue
        ordinary_rate=rounded.rate(event,acquired,pd.Timestamp(row['date']))
        unit_amount={Decimal('.20'):Decimal(printed['short']),Decimal('.10'):Decimal(printed['medium']),
                     Decimal(0):Decimal(0)}[ordinary_rate]
        by_printed=rounded.money(unit_amount * row['quantity'])
        by_rate=rounded.money(gross * ordinary_rate * row['quantity'])
        assert by_printed==by_rate
        checked.append(dict(date=row['date'],shares=row['quantity'],by_both_methods_cny=str(by_rate)))
    return dict(result,printed_tax_equivalence=checked)


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline),patch.object(audit,'verify_claim',verify_claim)):
        audit.run(sys.argv[1])
