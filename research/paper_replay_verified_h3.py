"""Replay the sealed H3 cohort against verified opening quotes and prior turnover."""
from collections import Counter
from decimal import Decimal
import math
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed, path, read, require, sha
from cash_settlement import ZERO, money, number
from physical_replay_v139 import buy_quantity, opening_guard, order_fees
from research.paper_replay_live_opening import CAPITAL
from run_cash_conservation_v139 import write


def public_tables(manifest, audit):
    committed(audit)
    receipt = read(audit)
    inventory_file = path(audit).with_name('source_hashes.json')
    assert sha(inventory_file) == receipt['source_hashes_sha256']
    inventory = read(inventory_file)
    manifest_file = path(manifest)
    assert sha(manifest_file) == inventory[str(manifest_file.relative_to(path('.')))]
    sources = {row['symbol']: row for row in read(manifest)['records'] if row['ok']}

    def table(symbol):
        source = sources[symbol]
        file = path(source['bars'])
        assert sha(file) == source['bars_sha256'] == inventory[str(file.relative_to(path('.')))]
        return pd.read_parquet(file).set_index('date')

    return table


def simulate(picks, frames, actions, sessions, bps):
    before_entry, entry, before_exit, exit_day = sessions
    cost = Decimal(bps) / 10000
    cash, positions, orders, unresolved = CAPITAL, {}, [], []
    for symbol in picks:
        prices = frames[symbol]
        reason = opening_guard(prices, entry, before_entry, 'buy')
        if reason:
            orders.append(dict(symbol=symbol, side='buy', shares=0, reason=reason))
            continue
        raw_open = number(prices.at[entry, 'raw_open'])
        price = raw_open * (1 + cost)
        capacity = int(number(prices.at[before_entry, 'amount']) * Decimal('.01') / raw_open) // 100 * 100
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
        reason = opening_guard(prices, exit_day, before_exit, 'sell')
        if actions[symbol]:
            reason = reason or 'POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS'
        if reason:
            unresolved.append(dict(symbol=symbol, shares=shares, reason=reason))
            continue
        raw_open = number(prices.at[exit_day, 'raw_open'])
        capacity = int(number(prices.at[before_exit, 'amount']) * Decimal('.01') / raw_open)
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
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    observation = read(spec['observation'])
    assessment, = observation['assessments']
    assert assessment['horizon'] == 3 and assessment['metrics']['paired_top_k_quotes_ready']
    assert assessment['targets_sha256'] == sha(spec['targets'])
    targets = read(spec['targets'])
    signal = read(spec['signal'])
    assert signal['signal_date'] == assessment['signal'] == spec['signal_date']
    entry, exit_day = (assessment['window'][k] for k in ('entry_date', 'exit_date'))
    original = {row['symbol']: row for row in read(spec['entry_history'])}
    before_close = public_tables(spec['prior_session_manifest'], spec['prior_session_audit'])
    due_close = public_tables(spec['exit_session_manifest'], spec['exit_session_audit'])
    picks = {}
    for model in MODELS:
        item = signal['rankings'][model]
        committed(item['file'])
        assert sha(item['file']) == item['sha256']
        picks[model] = pd.read_csv(path(item['file'])).symbol.head(20).tolist()
        assert len(set(picks[model])) == 20
    union = sorted(set().union(*map(set, picks.values())))
    assert len(union) == assessment['selected']
    names = [spec['signal_date'], entry, spec['prior_exit_session'], exit_day]
    audit_sessions = read(spec['exit_session_audit'])['benchmark_sessions']
    assert audit_sessions.index(entry) == audit_sessions.index(spec['signal_date']) + 1
    assert audit_sessions.index(exit_day) - audit_sessions.index(entry) == 3
    assert audit_sessions[audit_sessions.index(exit_day) - 1] == spec['prior_exit_session']
    frames, actions = {}, {}
    for symbol in union:
        target = targets[symbol]
        assert target['status'] == 'QUOTE_READY_EXECUTION_UNRESOLVED'
        assert target['risk_at_entry'] == target['risk_at_exit'] == 'DAY_CLOSE_NAME_RISK_SCREEN_ONLY'
        previous = original[symbol]
        assert sha(previous['bars']) == previous['bars_sha256']
        entry_bars = pd.read_parquet(path(previous['bars'])).set_index('date')
        before, first = (entry_bars.loc[day] for day in names[:2])
        prior = before_close(symbol).loc[names[2]]
        current = due_close(symbol)
        last = current.loc[exit_day]
        assert math.isclose(last.raw_open / first.raw_open - 1, target['raw_open_return'], abs_tol=1e-12)
        assert math.isclose(last.open / first.open - 1, target['canonical_open_return'], abs_tol=1e-12)
        for old, day in ((before, names[0]), (first, names[1]), (prior, names[2])):
            recent = current.loc[day]
            assert (old.raw_open, old.raw_close, old.adjust_factor) == (
                recent.raw_open, recent.raw_close, recent.adjust_factor)
        held_dates = audit_sessions[audit_sessions.index(entry):audit_sessions.index(exit_day) + 1]
        require(set(held_dates).issubset(current.index), f'Missing held dates for {symbol}')
        actions[symbol] = bool(current.loc[held_dates].adjust_factor.ne(first.adjust_factor).any())
        frame = pd.DataFrame([before, first, prior, last], index=pd.DatetimeIndex(names))
        frame['is_suspended'] = False
        frame['is_st'] = False
        frame['candidate_interval'] = True
        frames[symbol] = frame

    sessions = pd.DatetimeIndex(names)
    results = {model: [simulate(selected, frames, actions, sessions, bps) for bps in (5, 10, 20)]
               for model, selected in picks.items()}
    write(path(spec['report']), dict(status='FROZEN_SIGNAL_H3_OPENING_PAPER_SCENARIOS',
         checked_at=utcnow(), protocol_sha256=sha(protocol), principal_cny=int(CAPITAL),
         sessions=names, modeled_symbols=len(union), factor_status=dict(Counter(
             'CHANGED' if changed else 'UNCHANGED' for changed in actions.values())),
         actual_broker_reconciled=False, qualified_win_rate=None, scenario_results=results))
    print({model: [(r['slippage_bps'], r['net_pnl_cny'], len(r['unresolved'])) for r in values]
           for model, values in results.items()})


if __name__ == '__main__':
    run(sys.argv[1])
