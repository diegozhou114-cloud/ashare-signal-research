"""Apply previously audited cash entitlement terms to a later scheduled paper exit."""
from decimal import Decimal
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed, path, read, sha
from cash_settlement import money, number
from physical_replay_v139 import opening_guard, order_fees
from research.paper_replay_verified_h3 import public_tables
from research.settle_verified_h3_cash import cash_terms
from run_cash_conservation_v139 import write


def settle(scenario, terms, entry, due_day, previous_day, bars, risk, principal):
    symbol = terms['symbol']
    pending = [row for row in scenario['unresolved'] if row['symbol'] == symbol]
    if not pending:
        return scenario, False
    pending, = pending
    if pending['reason'] != 'POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS':
        return scenario, False
    assert entry <= terms['record_date'] < terms['pay_date'] <= due_day
    assert pd.Timestamp(due_day) <= pd.Timestamp(entry) + pd.DateOffset(months=1)
    quantity = pending['shares']
    bought, = [row for row in scenario['orders'] if row['symbol'] == symbol and row['side'] == 'buy']
    assert quantity == bought['shares'] > 0
    frame = bars.loc[[previous_day,due_day]].copy()
    frame.index = pd.DatetimeIndex(frame.index)
    frame['is_suspended'] = False
    frame['is_st'] = risk
    assert not opening_guard(frame, pd.Timestamp(due_day), pd.Timestamp(previous_day), 'sell')
    raw = number(bars.at[due_day,'raw_open'])
    capacity = int(number(bars.at[previous_day,'amount']) * Decimal('.01') / raw)
    if quantity > capacity:
        return scenario, False
    price = raw * (1 - Decimal(scenario['slippage_bps'])/10000)
    fees = order_fees(due_day,'sell',price*quantity)['total']
    proceeds = money(price*quantity-fees)
    credit = money(terms['cash_per_share']*quantity)
    liability = money(terms['short_tax_per_share']*quantity)
    orders = list(scenario['orders'])
    cash = Decimal(scenario['cash_at_scheduled_exit_cny'])
    assert cash == principal + sum(Decimal(row.get('cash_delta','0')) for row in orders)
    orders.extend([
        dict(symbol=symbol, side='cash_dividend', shares=quantity, cash_delta=str(credit)),
        dict(symbol=symbol, side='sell', shares=quantity, fee=str(fees), cash_delta=str(proceeds)),
        dict(symbol=symbol, side='dividend_tax', shares=quantity, cash_delta=str(-liability)),
    ])
    cash += proceeds+credit-liability
    assert cash == principal + sum(Decimal(row.get('cash_delta','0')) for row in orders)
    unresolved = [row for row in scenario['unresolved'] if row['symbol'] != symbol]
    update = dict(scenario, orders=orders, unresolved=unresolved, cash_at_scheduled_exit_cny=str(cash),
                  net_pnl_cny=None if unresolved else str(cash-principal))
    if scenario.get('unresolved_close_mark_cny') is not None:
        mark = Decimal(scenario['unresolved_close_mark_cny']) - money(number(bars.at[due_day,'raw_close'])*quantity)
        assert mark >= 0
        update['unresolved_close_mark_cny'] = str(mark)
    return update, True


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    opening = read(spec['opening_ledger'])
    paper = read(spec['opening_protocol'])
    assert opening['protocol_sha256'] == sha(spec['opening_protocol'])
    reference_path = spec['cash_reference']
    committed(reference_path)
    reference = read(reference_path)
    archived = read(reference['base_replay'])
    terms = cash_terms(reference, archived['sessions'])
    audit = read(paper['exit_audit'])
    exit_day = audit['day']
    assert not audit['unknown'] and exit_day == audit['benchmark_sessions'][-1]
    valuation = public_tables(paper['exit_manifest'], paper['exit_audit'])
    bars = valuation(terms['symbol'])
    assert bars.at[terms['record_date'],'adjust_factor'] != bars.at[terms['pay_date'],'adjust_factor']
    state, = [row for row in read(audit['current_universe']) if row['symbol'] == terms['symbol']]
    risk = state['reason'] is not None or state['provider_risk_member']
    count, cohorts = 0, []
    for cohort in opening['cohorts']:
        entry = cohort['window']['entry_date']
        assert cohort['window']['exit_date'] == exit_day
        scenarios = {}
        for model, group in cohort['scenario_results'].items():
            scenarios[model] = []
            for row in group:
                updated, resolved = settle(row,terms,entry,exit_day,audit['benchmark_sessions'][-2],bars,risk,
                                           Decimal(opening['principal_cny']))
                count += resolved
                scenarios[model].append(updated)
        cohorts.append(dict(cohort, scenario_results=scenarios))
    target = path(spec['report'])
    write(target, dict(opening, checked_at=utcnow(), protocol_sha256=sha(protocol), cohorts=cohorts,
        status='AUDITED_OPEN_PAIR_WITH_VERIFIED_CASH', cash_reference_sha256=sha(reference_path),
        cash_positions_resolved=count))
    print(count, 'cash-entitled paper positions resolved', flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
