"""Independently reconcile recent paper fills, fees, and remaining opening exposure."""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
import sys

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed, path, read, sha
from research.paper_replay_verified_h3 import public_tables
from research.replay_audited_open_pair import entry_halts, prior_halts
from run_cash_conservation_v139 import write


def cents(value):
    return value.quantize(Decimal('.01'), rounding=ROUND_HALF_UP)


def audit_scenario(scenario, entry, exit_day, before_entry, before_exit, valuation, principal,
                   exit_halts=(), entry_suspensions=(), prior_suspensions=()):
    cash, positions, purchase_count, sale_count = principal, {}, 0, 0
    rate = Decimal(scenario['slippage_bps']) / 10000
    buys = set()
    for order in scenario['orders']:
        symbol, side, quantity = (order[k] for k in ('symbol','side','shares'))
        assert side in ('buy','sell') and type(quantity) is int and quantity >= 0
        if side == 'buy':
            assert not sale_count and symbol not in buys and quantity % 100 == 0
            buys.add(symbol)
            assert len(buys) <= 20
            if symbol in entry_suspensions:
                assert quantity == 0 and order['reason'] == 'SUSPENDED_OR_UNKNOWN'
        else:
            assert symbol not in exit_halts and symbol not in prior_suspensions
        if not quantity:
            assert side == 'buy' and order['reason']
            continue
        assert entry < exit_day and entry >= '2023-08-28'
        day, previous = (entry, before_entry) if side == 'buy' else (exit_day, before_exit)
        bars = valuation(symbol)
        open_price = Decimal(str(bars.at[day,'raw_open']))
        notional = open_price * (1 + rate if side == 'buy' else 1 - rate) * quantity
        capacity = int(Decimal(str(bars.at[previous,'amount'])) * Decimal('.01') / open_price)
        assert quantity <= capacity
        costs = (max(Decimal(5), cents(Decimal('.0003')*notional)) +
                 cents(Decimal('.00001')*notional) +
                 (cents(Decimal('.0005')*notional) if side == 'sell' else Decimal(0)))
        delta = -cents(notional+costs) if side == 'buy' else cents(notional-costs)
        assert Decimal(order['fee']) == costs and Decimal(order['cash_delta']) == delta
        if side == 'buy':
            assert -delta <= min(principal/20, cash)
            positions[symbol] = quantity
            purchase_count += 1
        else:
            assert positions.pop(symbol) == quantity
            sale_count += 1
        cash += delta
    assert len(buys) == 20 and cash >= 0 and cash == Decimal(scenario['cash_at_scheduled_exit_cny'])
    unresolved = {item['symbol']:item['shares'] for item in scenario['unresolved']}
    assert len(unresolved) == len(scenario['unresolved']) and unresolved == positions
    halted = set(positions).intersection(exit_halts)
    assert all(item['reason'] == 'SUSPENDED_OR_UNKNOWN' for item in scenario['unresolved']
               if item['symbol'] in halted)
    assert all(item['reason'] == 'MISSING_ADJUSTED_GAP' for item in scenario['unresolved']
               if item['symbol'] in prior_suspensions and item['symbol'] not in halted)
    if 'unresolved_close_mark_cny' in scenario:
        if halted:
            assert scenario['unresolved_close_mark_cny'] is None
        else:
            mark = sum((cents(Decimal(str(valuation(symbol).at[exit_day,'raw_close']))*shares)
                        for symbol,shares in positions.items()), Decimal(0))
            assert mark == Decimal(scenario['unresolved_close_mark_cny'])
    assert scenario['net_pnl_cny'] == (None if positions else str(cash-principal))
    return dict(buy_orders=len(buys), purchases=purchase_count, sales=sale_count,
                pending=len(positions), settled=not positions)


def paper_valuation(paper, entry=None, before_exit=None):
    close = read(paper['exit_audit'])
    assert close['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS' and not close['unknown']
    exit_halts = set(close['excluded_whole_day_halts'])
    current = public_tables(paper['exit_manifest'], paper['exit_audit'])
    prior = public_tables(paper['prior_manifest'], paper['prior_audit'])
    prior_suspensions = prior_halts(paper, before_exit) if before_exit else set()
    if exit_halts.intersection(prior_suspensions):
        entries = public_tables(paper['entry_manifests'][entry], paper['entry_halt_audits'][entry])

    def valuation(symbol):
        if symbol in exit_halts and symbol in prior_suspensions:
            return entries(symbol)
        return prior(symbol) if symbol in exit_halts else current(symbol)

    return valuation, exit_halts


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    base = read(spec['paper_ledger'])
    assert base['protocol_sha256'] == sha(spec['paper_protocol'])
    assert base['status'] == 'AUDITED_OPEN_PAIR_PAPER_SCENARIOS'
    paper = read(spec['paper_protocol'])
    clock = read(paper['exit_audit'])['benchmark_sessions']
    outcomes = []
    for cohort in base['cohorts']:
        window = cohort['window']
        entry, exit_day = window['entry_date'], window['exit_date']
        before_entry, before_exit = (clock[clock.index(day) - 1] for day in (entry, exit_day))
        assert before_entry == cohort['signal_day'] and clock.index(exit_day)-clock.index(entry)==window['horizon_sessions']
        entry_suspensions = entry_halts(paper, entry)
        prior_suspensions = prior_halts(paper, before_exit)
        valuation, exit_halts = paper_valuation(paper, entry, before_exit)
        counts = Counter()
        for scenarios in cohort['scenario_results'].values():
            assert [r['slippage_bps'] for r in scenarios] == [5,10,20]
            for scenario in scenarios:
                counts.update(audit_scenario(scenario, entry, exit_day, before_entry, before_exit,
                                             valuation, Decimal(base['principal_cny']), exit_halts, entry_suspensions,
                                             prior_suspensions))
        outcomes.append(dict(signal_day=cohort['signal_day'], window=window, audited=dict(counts)))
    target = path(spec['report'])
    write(target, dict(status='PASS_INDEPENDENT_OPENING_PAPER_ACCOUNTING', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), outcomes=outcomes, actual_broker_reconciled=False))
    print(outcomes, flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
