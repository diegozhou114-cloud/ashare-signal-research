"""Independent historical fees, mixed rights and pure-cash Decimal audit."""
import ast
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_HALF_UP
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def money(value):
    return D(value).quantize(D('.01'), rounding=ROUND_HALF_UP)


def norm(value):
    if isinstance(value, dict):
        return {k:norm(v) for k,v in value.items() if v is not None}
    if isinstance(value, list):
        return [norm(v) for v in value]
    return value


def stable_rows(rows):
    rows = deepcopy(rows)
    for row in rows:
        if row.get('stale_marks_json') is not None:
            row['stale_marks_json'] = sorted(json.loads(row['stale_marks_json']), key=lambda x:x['symbol'])
    return norm(rows)


def check_economics(record, frames, events, sessions):
    detail, result = record['replay_detail'], record['result']
    journal, quantities, filled = detail['simulated_journal'], Counter(), []
    cash = D(200000)
    cash_by_date = {}
    for item in journal:
        cash += D(item['cash_delta'])
        cash_by_date[item['date']] = cash
        if item['kind'] in ('buy', 'sell'):
            quantity, price, fees = item['quantity'], D(item['price']), D(item['fees'])
            expected = money(quantity * price + fees) if item['kind'] == 'buy' else -money(quantity * price - fees)
            assert D(item['cash_delta']) == -expected
            quantities[item['symbol']] += quantity if item['kind'] == 'buy' else -quantity
            assert quantities[item['symbol']] >= 0
            filled.append(item)
        elif item['kind'] == 'MIXED_SHARE_CREDIT':
            assert item['quantity'] == item['bonus_qty'] + item['transfer_qty']
            assert D(item['cash_delta']) == 0 and item['new_share_tax_age_verified'] is False
            quantities[item['symbol']] += item['quantity']
    assert cash == D(result['end_cash_cny'])
    physical, tax = Counter(), Counter()
    for row in detail['physical_lots']: physical[row['symbol']] += row['quantity']
    for row in detail['tax_lots']: tax[row['symbol']] += row['quantity']
    assert {s:q for s,q in quantities.items() if q} == {s:q for s,q in physical.items() if q}
    assert sum(physical.values()) == result['end_physical_shares']
    # An interruption may occur before the day's close commits tax lots.
    if result['first_interruption'] is None:
        assert {s:q for s,q in physical.items() if q} == {s:q for s,q in tax.items() if q}
    orders = [o for o in detail['orders'] if o['filled_qty']]
    assert len(orders) == len(filled) == result['fills']
    for order, item in zip(orders, filled, strict=True):
        assert (order['date'], order['symbol'], order['side'], order['filled_qty']) == (item['date'], item['symbol'], item['kind'], item['quantity'])
        assert D(order['price']) == D(item['price']) and D(order['fees']) == D(item['fees'])
        frame, day = frames[order['symbol']], pd.Timestamp(order['date'])
        raw = D(str(frame.at[day, 'raw_open']))
        sign = 1 if order['side'] == 'buy' else -1
        assert D(order['price']) == raw * (1 + sign * D(result['slippage_bps']) / 10000)
        notional = D(order['price']) * order['filled_qty']
        # Historical fee scenario; pre-Aug2015 transfer charges remain unverified.
        fee = max(D(5), money(notional * D('.0003')))
        fee += money(notional * (D('.00001') if day >= pd.Timestamp('2022-04-29') else D('.00002')))
        if order['side'] == 'sell':
            fee += money(notional * (D('.0005') if day >= pd.Timestamp('2023-08-28') else D('.001')))
        assert D(order['fees']) == fee and D(order['notional']) == money(notional)
        previous = sessions[sessions.get_loc(day) - 1]
        assert previous in frame.index and raw * order['filled_qty'] <= D(str(frame.at[previous, 'amount'])) * D('.01')
        if order['side'] == 'buy': assert order['filled_qty'] % 100 == 0
    new_claims = []
    for claim in detail['claims']:
        event = claim['event']
        if event['event_id'] not in events:
            continue
        assert event == events[event['event_id']]
        assert claim['original_qty'] > 0 and claim['remaining_qty'] in (0, claim['original_qty'])
        qty = claim['original_qty']
        entitlement = sum((j['quantity'] if j['kind'] == 'buy' else -j['quantity']) for j in journal
                          if j.get('symbol') == event['symbol'] and j['kind'] in ('buy', 'sell') and j['date'] <= event['record_date'])
        assert entitlement == qty
        assert D(claim['gross']) == money(D(event['cash_per_share']) * qty)
        assert D(claim['net_cash']) == money(D(event['announced_net_cash_per_share']) * qty)
        assert D(claim['upfront_tax']) == D(claim['gross']) - D(claim['net_cash'])
        assert D(claim['locked_tax']) == money(D(event['announced_short_supplement_per_old_share']) * (qty - claim['remaining_qty']))
        assert D(claim['tax_paid']) == -sum((D(j['cash_delta']) for j in journal if j['kind'] == 'SIMULATED_TAX_DEBIT' and j['event_id'] == event['event_id']), D(0))
        if claim['paid']:
            paid = [j for j in journal if j['kind'] == 'cash_dividend' and j['event_id'] == event['event_id']]
            assert len(paid) == 1 and paid[0]['date'] == event['pay_date']
            assert D(paid[0]['cash_delta']) == D(claim['net_cash'])
        credits = [j for j in journal if j['kind'] == 'MIXED_SHARE_CREDIT' and j['event_id'] == event['event_id']]
        has_shares = D(event['bonus_per_share']) + D(event['transfer_per_share']) > 0
        if has_shares and claim['active']:
            assert len(credits) == 1 and credits[0]['date'] == event['credit_date']
            assert D(credits[0]['bonus_qty']) == qty * D(event['bonus_per_share'])
            assert D(credits[0]['transfer_qty']) == qty * D(event['transfer_per_share'])
            for lot in detail['tax_lots']:
                if lot.get('event_id') == event['event_id']:
                    assert lot['acquired'] is None and lot['tax_age_unknown'] is True
        else:
            assert not credits
        if not has_shares:
            assert 'credit_date' not in event and 'first_trading_date' not in event
        new_claims.append(dict(event_id=event['event_id'], original_qty=qty, paid=claim['paid'], remaining_qty=claim['remaining_qty'],
                               gross=claim['gross'], initial_net=claim['net_cash'], supplement_paid=claim['tax_paid']))
    for batch in detail['batches']:
        trades = [o for o in orders if o['batch_id'] == batch['batch_id']]
        costs = sum((money(D(o['notional']) + D(o['fees'])) for o in trades if o['side'] == 'buy'), D(0))
        proceeds = sum((money(D(o['notional']) - D(o['fees'])) for o in trades if o['side'] == 'sell'), D(0))
        assert D(batch['entry_cost']) == costs and D(batch['sale_proceeds']) == proceeds
        if batch['net_pnl_cny'] is not None:
            dividend = sum((D(c['net_cash']) - D(c['locked_tax']) for c in detail['claims'] if c.get('economic_batch_id') == batch['batch_id']), D(0))
            assert D(batch['net_pnl_cny']) == money(proceeds - costs + dividend)
    if result['net_return'] is not None:
        assert not result['reasons'] and not result['unknown_execution_inputs']
        assert result['first_interruption'] is None and not result['end_physical_shares']
        assert all(c['active'] and c['paid'] and not c['remaining_qty'] and D(c['locked_tax']) == D(c['tax_paid']) for c in detail['claims'])
        assert all(e['state'] == 'KNOWN_DIAGNOSTIC' for e in detail['equity'])
        assert D(result['net_pnl_cny']) == cash - 200000 == sum((D(b['net_pnl_cny']) for b in detail['batches']), D(0))
        assert result['net_return'] == float((cash - 200000) / 200000)
    return new_claims
