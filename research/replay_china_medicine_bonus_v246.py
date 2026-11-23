"""Replay the verified stock dividend using the existing whole-share ledger."""
from decimal import Decimal, ROUND_HALF_UP
import socket
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from replay_verified_modern_cash import offline
import replay_modern_stock_and_cash as prior
from run_cash_conservation_v139 import ROOT, read, sha
import verify_issuer_cash_v190 as audit


def events(path):
    evidence = read(path)
    assert evidence['status'] == 'PASS_CHINA_MEHECO_IMPLEMENTED_STOCK_DIVIDEND_AND_TAX_BASIS'
    event, = evidence['accepted_events']
    assert sha(event['source_file']) == event['primary_sha256']
    for ref in event['field_evidence'].values():
        assert sha(ref['source_file']) == ref['source_sha256']
        body = PdfReader(ROOT / ref['source_file']).pages[ref['page'] - 1].extract_text()
        assert body[ref['start']:ref['end']] == ref['quote']
    return [event]


class StockDividendLedger(prior.ModernStockCashLedger):
    inherited_stock_events = ()

    def __init__(self, capital, sessions, cash_events, mixed_events=()):
        added = [e for e in mixed_events if e['event_id'].startswith('v246_')]
        assert len(added) <= 1 and all(e in self.approved for e in added)
        assert not any(e['event_id'].startswith('v246_') for e in cash_events)
        inherited = [e for e in mixed_events if e not in added]
        with patch.object(self, 'approved', self.inherited_stock_events):
            super().__init__(capital, sessions, cash_events, inherited)
        for event in added:
            assert not any((e['symbol'], e['ex_date']) == (event['symbol'], event['ex_date']) for e in self.events)
            indices = [self.calendar.get_loc(pd.Timestamp(event[key])) for key in
                       ('record_date', 'ex_date', 'issuer_listing_date', 'first_trading_date')]
            assert indices[0] + 1 == indices[1] <= indices[2] and indices[2] + 1 == indices[3]
        self.events.extend(added)


def replay(protocol):
    spec = read(protocol)
    inherited = prior.proof_events(spec['inherited_mixed_source'])
    base_events = prior.replay.audited_events
    with (patch.object(prior, 'proof_events', events), patch.object(prior, 'ModernStockCashLedger', StockDividendLedger),
          patch.object(StockDividendLedger, 'inherited_stock_events', tuple(inherited)),
          patch.object(prior.replay, 'audited_events', lambda: base_events() + inherited)):
        prior.run(protocol)


def money(value):
    return value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def verify_claim(event, detail, claim):
    journal, symbol = detail['simulated_journal'], event['symbol']
    assert claim['event'] == event and event['actual_share_credit_time'] is None
    known_days = {row['date'] for row in detail['equity'] if row['state'] == 'KNOWN_DIAGNOSTIC'}
    buy, = [r for r in journal if r.get('symbol') == symbol and r['kind'] == 'buy']
    assert buy['quantity'] == claim['original_qty'] > 0 and buy['date'] <= event['record_date']
    old = claim['original_qty']
    expected_shares = Decimal('.4') * old
    assert expected_shares == int(expected_shares)
    cash = money(Decimal('.18168') * old)
    assert Decimal(claim['gross']) == Decimal(claim['net_cash']) == cash and Decimal(claim['upfront_tax']) == 0
    entries = [r for r in journal if r.get('event_id') == event['event_id']]
    shares = [r for r in entries if r['kind'] == 'MIXED_SHARE_CREDIT']
    payments = [r for r in entries if r['kind'] == 'cash_dividend']
    if event['ex_date'] in known_days:
        credit, = shares
        assert credit['date'] == event['ex_date'] and credit['original_qty'] == old
        assert credit['quantity'] == credit['bonus_qty'] == expected_shares and credit['transfer_qty'] == 0
        assert Decimal(credit['cash_delta']) == 0 and credit['new_share_tax_age_verified'] is False
    else:
        assert not shares
    assert claim['paid'] == (event['pay_date'] in known_days)
    assert [(r['date'], Decimal(r['cash_delta'])) for r in payments] == (
        [(event['pay_date'], cash)] if claim['paid'] else [])
    sales = [r for r in journal if r.get('symbol') == symbol and r['kind'] == 'sell' and r['date'] in known_days]
    tax_basis = Decimal('.18168') + Decimal('.4') * Decimal(event['stock_dividend_face_cny'])
    assert tax_basis == Decimal(event['original_share_taxable_income'])
    liability = money(tax_basis * Decimal('.20') * old)
    if sales:
        sale, = sales
        assert sale['date'] >= event['first_trading_date'] and sale['quantity'] == old + expected_shares
        assert pd.Timestamp(sale['date']) <= pd.Timestamp(buy['date']) + pd.DateOffset(months=1)
    assert claim['remaining_qty'] == (0 if sales else old)
    assert Decimal(claim['locked_tax']) == (liability if sales else 0)
    paid = -sum((Decimal(r['cash_delta']) for r in entries if r['kind'] == 'SIMULATED_TAX_DEBIT'), Decimal(0))
    assert Decimal(claim['tax_paid']) == paid
    assert 0 <= paid <= Decimal(claim['locked_tax'])
    return dict(event_id=event['event_id'], qty=old, cash_cny=str(cash), paid=claim['paid'],
                credited_bonus_shares=int(expected_shares) if shares else 0,
                tax_paid_cny=str(paid), short_holding_tax_cny=str(liability))


if __name__ == '__main__':
    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline), patch.object(audit, 'verify_claim', verify_claim)):
        {'replay': replay, 'audit': audit.run}[sys.argv[1]](sys.argv[2])
