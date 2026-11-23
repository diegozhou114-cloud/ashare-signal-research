"""Independent natural-period and partial-disposal audit for the two cash events."""
from collections import defaultdict
from decimal import Decimal as D

import pandas as pd

from check_economics_v129 import check_economics as check_prior_economics
from check_economics_v129 import money


def rate(event, acquired, day):
    acquired, day = pd.Timestamp(acquired), pd.Timestamp(day)
    assert acquired <= day
    # Both new events have2015 record dates and the frozen sample starts2013;
    # an acquisition on leap-day2012 is outside this audit's actual scope.
    assert not (acquired.month == 2 and acquired.day == 29)
    legacy = event['record_date'] < '2015-09-08'
    if day <= acquired + pd.DateOffset(months=1): total = D('.20')
    elif day <= acquired + pd.DateOffset(years=1): total = D('.10')
    else: total = D('.05') if legacy else D(0)
    return total - (D('.05') if legacy else D(0))


def check_economics(record, frames, events, sessions):
    new = {k:e for k, e in events.items() if k.startswith('v138_')}
    old = {k:e for k, e in events.items() if not k.startswith('v138_')}
    checked = check_prior_economics(record, frames, old, sessions)
    detail = record['replay_detail']; journal = detail['simulated_journal']
    histories = []
    for c in detail['claims']:
        event = c['event']; ident = event['event_id']
        if ident not in new: continue
        assert event == new[ident] and not event.get('literal_mixed_coefficients')
        assert event['bonus_per_share'] == event['transfer_per_share'] == '0'
        assert 'credit_date' not in event and 'first_trading_date' not in event
        assert not any(j['kind'] == 'MIXED_SHARE_CREDIT' and j.get('event_id') == ident for j in journal)
        lot = detail['tax_lots'][c['lot_id']]
        assert lot['id'] == c['lot_id'] and lot['symbol'] == event['symbol']
        assert not lot.get('tax_age_unknown') and lot['acquired'] is not None
        acquired = pd.Timestamp(lot['acquired'])
        assert acquired <= pd.Timestamp(event['record_date'])
        original_lots = [l for l in detail['tax_lots'] if l['symbol'] == event['symbol']
            and l.get('acquired') is not None and pd.Timestamp(l['acquired']) <= pd.Timestamp(event['record_date'])]
        assert len(original_lots) == 1, 'Audit requires the actual single-original-lot reset cohort'
        qty = sum((j['quantity'] if j['kind'] == 'buy' else -j['quantity']) for j in journal
            if j.get('symbol') == event['symbol'] and j['kind'] in ('buy', 'sell') and j['date'] <= event['record_date'])
        assert qty == c['original_qty'] > 0 and 0 <= c['remaining_qty'] <= qty
        gross = money(D(event['cash_per_share']) * qty)
        initial = money(D(event['announced_net_cash_per_share']) * qty)
        assert D(c['gross']) == gross and D(c['net_cash']) == initial
        assert D(c['upfront_tax']) == gross - initial
        trade_net, close_net = defaultdict(int), {}
        for j in journal:
            if j.get('symbol') != event['symbol'] or j['date'] <= event['record_date']: continue
            if j['kind'] in ('buy', 'sell'):
                trade_net[j['date']] += j['quantity'] if j['kind'] == 'buy' else -j['quantity']
            elif j['kind'] == 'daily_net_tax_position':
                assert j['date'] not in close_net
                close_net[j['date']] = j['net_quantity']
        known = {s['date'] for s in detail['equity'] if s['state'] == 'KNOWN_DIAGNOSTIC'}
        for day, net in trade_net.items():
            if day in known and net: assert close_net.get(day) == net
        remaining, locked, changes = qty, D(0), []
        for day, net in sorted(close_net.items()):
            assert net == trade_net[day] and net != 0
            affected = min(-net, remaining) if net < 0 else 0
            amount = money(D(event['cash_per_share']) * affected * rate(event, acquired, day))
            remaining -= affected; locked += amount
            changes.append(dict(date=day, quantity=affected, amount=amount))
        assert c['remaining_qty'] == remaining and D(c['locked_tax']) == locked
        debits = [j for j in journal if j['kind'] == 'SIMULATED_TAX_DEBIT' and j.get('event_id') == ident]
        paid = -sum((D(j['cash_delta']) for j in debits), D(0))
        assert D(c['tax_paid']) == paid and 0 <= paid <= locked
        credits = [j for j in journal if j['kind'] == 'cash_dividend' and j.get('event_id') == ident]
        if c['paid']:
            assert len(credits) == 1 and credits[0]['date'] == event['pay_date']
            assert D(credits[0]['cash_delta']) == initial
        else: assert not credits
        histories.append((c, acquired, changes, debits, credits))
        checked.append(dict(event_id=ident, original_qty=qty, paid=c['paid'], remaining_qty=remaining,
            gross=c['gross'], initial_net=c['net_cash'], supplement_paid=c['tax_paid'],
            holding_period_audit='NATURAL_MONTH_YEAR_DAILY_NET_FIFO'))
    # Independently reconstruct cash receivables and natural-period reserves
    # when the complete claim set belongs to this new cash domain.
    if histories and len(histories) == len(detail['claims']):
        for snap in detail['equity']:
            if snap['state'] != 'KNOWN_DIAGNOSTIC': continue
            day = snap['date']; reserve, receivable = D(0), D(0)
            for c, acquired, changes, debits, credits in histories:
                e = c['event']
                if day < e['ex_date']: continue
                disposed = sum(x['quantity'] for x in changes if x['date'] <= day)
                locked = sum((x['amount'] for x in changes if x['date'] <= day), D(0))
                paid = -sum((D(j['cash_delta']) for j in debits if j['date'] <= day), D(0))
                reserve += money(D(e['cash_per_share']) * (c['original_qty'] - disposed) * rate(e, acquired, day)) + locked - paid
                if not any(j['date'] <= day for j in credits): receivable += D(c['net_cash'])
            assert D(snap['dividend_receivable']) == receivable
            assert D(snap['dividend_tax_reserve']) == reserve
    return checked
