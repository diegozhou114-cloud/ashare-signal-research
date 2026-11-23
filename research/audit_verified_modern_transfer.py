"""Verify the cash claim and the share entitlement separately."""
from decimal import Decimal
import socket
import sys
from unittest.mock import patch

import audit_verified_modern_cash_rounding as cash
from replay_verified_modern_cash import offline
import verify_issuer_cash_v190 as audit


def verify_claim(event, detail, claim):
    result=cash.verify_claim(event,detail,claim)
    original=claim['original_qty']
    transferred=Decimal(event['transfer_per_share'])*original
    assert transferred==int(transferred) and event['bonus_per_share']=='0'
    credit,=[row for row in detail['simulated_journal']
             if row['kind']=='MIXED_SHARE_CREDIT' and row['event_id']==event['event_id']]
    assert credit['original_qty']==original and credit['transfer_qty']==credit['quantity']==transferred
    assert credit['bonus_qty']==0 and Decimal(credit['cash_delta'])==0
    assert credit['date']==event['ex_date'] and credit['new_share_tax_age_verified'] is False
    assert event['actual_share_credit_time'] is None
    for row in detail['orders']:
        if row['symbol']==event['symbol'] and row['side']=='sell' and row['filled_qty']:
            assert row['date']>=event['first_trading_date']
            assert row['filled_qty']==original+transferred
    return dict(result,transferred_shares=int(transferred),
                valuation_recognition_date=event['ex_date'],
                issuer_listing_date=event['issuer_listing_date'],
                first_simulated_sale_date=event['first_trading_date'])


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline),patch.object(audit,'verify_claim',verify_claim)):
        audit.run(sys.argv[1])
