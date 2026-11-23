"""Apply the frozen H1 paper execution assumptions to independently matched openings."""
from collections import Counter
from decimal import Decimal
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import sha, utcnow
from asr_forward_akshare_v80 import current_context
from asr_signal_audit_v87 import committed, path, read
from asr_sina_factors_v79 import normalize_factor_response
from cash_settlement import ZERO, money, number
from physical_replay_v139 import buy_quantity, opening_guard, order_fees
from run_cash_conservation_v139 import ROOT, write

CAPITAL = Decimal('200000')


def inputs(spec):
    quote = read(spec['opening_audit'])
    manifest = read(spec['factor_manifest'])
    raw_quotes = read(spec['raw_opening_receipts'])
    assert quote['exit'] == raw_quotes['day'] == spec['exit']
    assert quote['entry'] == spec['entry'] and quote['signal'] == spec['signal_date']
    _, _, day_context = current_context(dict(day=spec['entry'], context_protocol=spec['entry_context']))
    roster = {row['symbol']: row for row in read(day_context['current_universe'])}
    actual = {row['symbol']: row for row in read(spec['entry_sources'])}
    factors = {row['symbol']: row for row in manifest['records']}
    assert set(factors) == set(quote['targets'])
    previous, entry, exit_day = (pd.Timestamp(spec[key]) for key in ('signal_date', 'entry', 'exit'))
    frames, factor_changes = {}, {}
    for symbol, target in quote['targets'].items():
        row = actual[symbol]
        assert sha(path(row['bars'])) == row['bars_sha256']
        original = pd.read_parquet(path(row['bars'])).set_index('date')
        prev, first = original.loc[spec['signal_date']], original.loc[spec['entry']]
        state = roster[symbol]
        assert state['reason'] is None and not state['provider_risk_member']
        out = target['exit_raw_open'] if target['status'] == 'MATCHED_ACTUAL_OPEN_PRICES' else None
        if out is None:
            assert target['status'] == 'EXCHANGE_CONFIRMED_WHOLE_DAY_HALT'
        factor = factors[symbol]
        action = None
        value = None
        if factor['ok'] and out is not None:
            source = path(factor['source_response'])
            assert sha(source) == factor['source_response_sha256']
            rows = normalize_factor_response(source.read_text(), symbol)
            known = rows.loc[rows.date.le(spec['exit']), 'factor']
            assert len(known)
            value = float(Decimal(out)) * float(known.iloc[-1])
            action = float(known.iloc[-1]) != float(first.adjust_factor)
            assert float(target['entry_raw_open']) == float(first.raw_open)
        live_st = None
        if out is not None:
            names = [feed['records'][symbol]['name'] for feed in raw_quotes['sources'].values()]
            flags = {name.replace(' ', '').startswith(('ST', '*ST')) for name in names}
            assert len(flags) == 1
            live_st = flags.pop()
        frames[symbol] = pd.DataFrame([
            dict(raw_open=prev.raw_open, open=prev.open, close=prev.close, amount=prev.amount,
                 is_suspended=False, is_st=False, candidate_interval=True),
            dict(raw_open=first.raw_open, open=first.open, close=first.close, amount=first.amount,
                 is_suspended=False, is_st=False, candidate_interval=True),
            dict(raw_open=float(out) if out else None, open=value, close=None, amount=None,
                 is_suspended=out is None, is_st=live_st, candidate_interval=True)
        ], index=[previous, entry, exit_day])
        factor_changes[symbol] = action
    return frames, factor_changes


def paper(picks, frames, actions, spec, bps):
    prev, entry, exit_day = (pd.Timestamp(spec[key]) for key in ('signal_date', 'entry', 'exit'))
    cash, positions, orders, unresolved = CAPITAL, {}, [], []
    cost = Decimal(bps) / 10000
    for symbol in picks:
        prices = frames[symbol]
        reason = opening_guard(prices, entry, prev, 'buy')
        if reason:
            orders.append(dict(symbol=symbol, side='buy', shares=0, reason=reason))
            continue
        raw_open = number(prices.at[entry, 'raw_open'])
        price = raw_open * (1 + cost)
        capacity = int(number(prices.at[prev, 'amount']) * Decimal('.01') / raw_open) // 100 * 100
        shares = min(capacity, buy_quantity(entry, price, min(CAPITAL / 20, cash)))
        if not shares:
            orders.append(dict(symbol=symbol, side='buy', shares=0, reason='CASH_LOT_OR_CAPACITY'))
            continue
        fee = order_fees(entry, 'buy', price * shares)['total']
        debit = money(price * shares + fee)
        cash -= debit
        positions[symbol] = shares
        orders.append(dict(symbol=symbol, side='buy', shares=shares, fee=str(fee), cash_delta=str(-debit)))
    for symbol, shares in positions.items():
        prices = frames[symbol]
        reason = opening_guard(prices, exit_day, entry, 'sell')
        if actions[symbol] and not reason:
            reason = 'POTENTIAL_CORPORATE_ACTION'
        if reason:
            unresolved.append(dict(symbol=symbol, shares=shares, reason=reason))
            continue
        raw_open = number(prices.at[exit_day, 'raw_open'])
        capacity = int(number(prices.at[entry, 'amount']) * Decimal('.01') / raw_open)
        if shares > capacity:
            unresolved.append(dict(symbol=symbol, shares=shares, reason='CAPACITY_LIMIT'))
            continue
        price = raw_open * (1 - cost)
        fee = order_fees(exit_day, 'sell', price * shares)['total']
        credit = money(price * shares - fee)
        cash += credit
        orders.append(dict(symbol=symbol, side='sell', shares=shares, fee=str(fee), cash_delta=str(credit)))
    assert cash >= 0 and cash == CAPITAL + sum((Decimal(r.get('cash_delta', '0')) for r in orders), ZERO)
    return dict(slippage_bps=bps, net_pnl_cny=str(cash - CAPITAL) if not unresolved else None,
                cash_at_scheduled_exit_cny=str(cash), unresolved=unresolved, orders=orders)


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, expected in spec['frozen_sha256'].items():
        assert sha(path(file)) == expected, file
    frames, actions = inputs(spec)
    signal = read(spec['signal'])
    assert signal['signal_date'] == spec['signal_date']
    results = {}
    for model, source in signal['rankings'].items():
        assert sha(path(source['file'])) == source['sha256']
        picks = pd.read_csv(path(source['file'])).symbol.head(20).tolist()
        results[model] = [paper(picks, frames, actions, spec, bps) for bps in (5, 10, 20)]
    write(ROOT / spec['report'], dict(status='FROZEN_SIGNAL_H1_OPENING_PAPER_SCENARIOS', checked_at=utcnow(),
        protocol_sha256=sha(path(protocol)), modeled_symbols=len(frames), principal_cny=int(CAPITAL),
        factor_status=dict(Counter('UNCHANGED' if v is False else 'CHANGED' if v else 'UNAVAILABLE' for v in actions.values())),
        actual_broker_reconciled=False, qualified_win_rate=None, scenario_results=results))
    print({m: [(r['slippage_bps'], r['net_pnl_cny'], len(r['unresolved'])) for r in entries]
           for m, entries in results.items()})


if __name__ == '__main__':
    run(sys.argv[1])
