"""Carry pending paper exits to the next audited trading session."""
from decimal import Decimal
import re
import sys

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed, path, read, sha
from cash_settlement import ZERO, money, number
from physical_replay_v139 import opening_guard, order_fees
from research.paper_replay_verified_h3 import public_tables
from run_cash_conservation_v139 import write


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    base = read(spec['base_replay'])
    original = read(spec['original_protocol'])
    assert base['status'] in ('FROZEN_SIGNAL_H1_OPENING_PAPER_SCENARIOS', 'FROZEN_SIGNAL_PAPER_EXIT_CONTINUATION')
    day, prior_day = spec['exit_day'], base.get('last_exit_attempt', original['exit'])
    assert base['actual_broker_reconciled'] is False and base['qualified_win_rate'] is None
    capital = Decimal(base['principal_cny'])
    today_audit = read(spec['exit_session_audit'])
    prior_audit = read(spec['prior_session_audit'])
    assert today_audit['day'] == day and prior_audit['day'] == prior_day
    benchmark = today_audit['benchmark_sessions']
    assert benchmark.index(day) == benchmark.index(prior_day) + 1
    assert benchmark.index(original['entry']) < benchmark.index(day)
    raw_paper = {row['symbol']:row for row in read(original['entry_sources'])}
    previous_close = public_tables(spec['prior_session_manifest'], spec['prior_session_audit'])
    current_close = public_tables(spec['exit_session_manifest'], spec['exit_session_audit'])
    open_confirmed_halts = set(prior_audit['excluded_whole_day_halts'])
    current_universe = {r['symbol']:r for r in read(today_audit['current_universe'])}
    index = read(spec['public_actions_wire'])
    index_receipt = read(spec['public_actions_receipt'])
    assert index_receipt['sha256'] == sha(spec['public_actions_wire'])
    assert index['success'] and index['result']['pages'] == 1
    assert index['result']['count'] == len(index['result']['data']) == index_receipt['rows']
    bounds = re.fullmatch(r"\(EX_DIVIDEND_DATE>='(\d{4}-\d{2}-\d{2})'\)"
                          r"\(EX_DIVIDEND_DATE<='(\d{4}-\d{2}-\d{2})'\)", index_receipt['params']['filter'])
    assert bounds and bounds[1] <= original['entry'] and bounds[2] == day
    relevant_actions = {row['SECURITY_CODE'] for row in index['result']['data']
                        if original['entry'] < row['EX_DIVIDEND_DATE'][:10] <= day}
    results, checked = {}, []
    for model, scenarios in base['scenario_results'].items():
        results[model] = []
        for scenario in scenarios:
            if not scenario['unresolved']:
                results[model].append(scenario)
                continue
            orders, unresolved = list(scenario['orders']), []
            cash = Decimal(scenario.get('cash_at_last_exit_attempt_cny', scenario['cash_at_scheduled_exit_cny']))
            assert cash == capital + sum((Decimal(order.get('cash_delta', '0')) for order in orders), ZERO)
            marked = ZERO
            for item in scenario['unresolved']:
                symbol, quantity = item['symbol'], item['shares']
                entry = raw_paper[symbol]
                assert sha(entry['bars']) == entry['bars_sha256']
                entry_bar = pd.read_parquet(path(entry['bars'])).set_index('date').loc[original['entry']]
                session_table = current_close(symbol)
                assert entry_bar.raw_open == session_table.at[original['entry'], 'raw_open']
                held = session_table.loc[original['entry']:day]
                assert len(held) >= 2 and day in held.index
                still_held = sum(row['shares'] for row in orders if row['symbol'] == symbol and row['side'] == 'buy') - sum(
                    row['shares'] for row in orders if row['symbol'] == symbol and row['side'] == 'sell')
                assert quantity == still_held > 0
                today = session_table.loc[day]
                assert today.raw_open > 0 and today.raw_close > 0
                r = current_universe[symbol]
                risk_screen = r['reason'] is not None or r['provider_risk_member']
                if prior_day not in session_table.index:
                    assert symbol in open_confirmed_halts
                    reason = 'MISSING_PREVIOUS_SESSION'
                else:
                    prior = previous_close(symbol).loc[prior_day]
                    latest = session_table.loc[prior_day]
                    assert (prior.raw_open, prior.raw_close, prior.adjust_factor) == (
                        latest.raw_open, latest.raw_close, latest.adjust_factor)
                    frame = pd.DataFrame([prior, today], index=pd.DatetimeIndex([prior_day, day]))
                    frame['is_suspended'] = False
                    frame['is_st'] = risk_screen
                    reason = opening_guard(frame, pd.Timestamp(day), pd.Timestamp(prior_day), 'sell')
                    capacity = int(number(prior.amount) * Decimal('.01') / number(today.raw_open))
                    if quantity > capacity:
                        reason = reason or 'CAPACITY_LIMIT'
                if held.adjust_factor.ne(entry_bar.adjust_factor).any() or symbol[2:] in relevant_actions:
                    reason = reason or 'POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS'
                checked.append(dict(symbol=symbol, model=model, slippage_bps=scenario['slippage_bps'],
                    day=day, prior_day=prior_day, reason=reason,
                    confirmed_prior_halt=symbol in open_confirmed_halts,
                    source_bar_date=day, same_date_risk_screen_only=True))
                if reason:
                    unresolved.append(dict(symbol=symbol, shares=quantity, reason=reason))
                    marked += money(number(today.raw_close) * quantity)
                    continue
                price = number(today.raw_open) * (1 - Decimal(scenario['slippage_bps']) / 10000)
                fee = order_fees(day, 'sell', price * quantity)['total']
                proceeds = money(price * quantity - fee)
                cash += proceeds
                orders.append(dict(symbol=symbol, side='sell', shares=quantity, execution_day=day,
                                   fee=str(fee), cash_delta=str(proceeds)))
            assert cash == capital + sum((Decimal(order.get('cash_delta', '0')) for order in orders), ZERO)
            results[model].append(dict(scenario, orders=orders, unresolved=unresolved,
                net_pnl_cny=str(cash - capital) if not unresolved else None, cash_at_last_exit_attempt_cny=str(cash),
                remaining_close_mark_cny=str(marked), marked_account_value_cny=str(cash + marked)))
    write(path(spec['report']), dict(base, status='FROZEN_SIGNAL_PAPER_EXIT_CONTINUATION',
         checked_at=utcnow(), protocol_sha256=sha(protocol), last_exit_attempt=day,
         original_due_session=original['exit'], scenario_results=results, checked=checked))
    print({model: [(r['slippage_bps'],r['net_pnl_cny'],len(r['unresolved'])) for r in cases]
           for model,cases in results.items()})


if __name__ == '__main__':
    run(sys.argv[1])
