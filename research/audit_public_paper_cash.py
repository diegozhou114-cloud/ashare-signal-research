"""Verify the cash and sale additions to a sealed opening paper ledger."""
from decimal import Decimal

import pandas as pd

from asr_signal_audit_v87 import committed, read, sha
from physical_replay_v139 import opening_guard
from research.audit_public_paper_ledger import audit_scenario, cents, paper_valuation
from research.replay_audited_open_pair import entry_halts, prior_halts
from research.sealed_audit_inputs import check_sealed_inputs
from research.settle_verified_h3_cash import cash_terms


def audit_cash_overlay(protocol, accounting):
    committed(protocol)
    spec = read(protocol)
    source = spec['cash_reference']
    expected = [source, spec['opening_ledger'], spec['opening_protocol'], accounting['report']]
    assert all(file in spec['frozen_sha256'] for file in expected)
    check_sealed_inputs(spec['report'], spec['frozen_sha256'])
    assert (spec['opening_ledger'], spec['opening_protocol']) == (
        accounting['paper_ledger'], accounting['paper_protocol'])
    committed(source)
    reference = read(source)
    for file, digest in reference['frozen_sha256'].items():
        assert sha(file) == digest, file
    terms = cash_terms(reference, read(reference['base_replay'])['sessions'])
    original, cash = read(spec['opening_ledger']), read(spec['report'])
    assert cash['status'] == 'AUDITED_OPEN_PAIR_WITH_VERIFIED_CASH'
    assert cash['protocol_sha256'] == sha(protocol)
    assert cash['cash_reference_sha256'] == sha(source)
    assert cash['principal_cny'] == original['principal_cny']

    paper = read(spec['opening_protocol'])
    close = read(paper['exit_audit'])
    assert close['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS' and not close['unknown']
    days = close['benchmark_sessions']
    principal = Decimal(original['principal_cny'])
    symbol = terms['symbol']
    state, = [row for row in read(close['current_universe']) if row['symbol'] == symbol]
    assert sha(close['current_universe']) == close['current_universe_sha256']
    resolved = 0
    for base, after in zip(original['cohorts'], cash['cohorts'], strict=True):
        assert dict(after, scenario_results=base['scenario_results']) == base
        window = base['window']
        entry, due = window['entry_date'], window['exit_date']
        assert due == close['day'] == days[-1]
        previous = days[-2]
        valuation, exit_halts = paper_valuation(paper, entry, previous)
        entry_suspensions, prior_suspensions = entry_halts(paper, entry), prior_halts(paper, previous)
        assert after['scenario_results'].keys() == base['scenario_results'].keys()
        for model, rows in base['scenario_results'].items():
            for before, settled in zip(rows, after['scenario_results'][model], strict=True):
                if before == settled:
                    continue
                pending, = [row for row in before['unresolved'] if row['symbol'] == symbol]
                assert pending['reason'] == 'POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS'
                assert entry <= terms['record_date'] < terms['pay_date'] <= due
                assert pd.Timestamp(due) <= pd.Timestamp(entry) + pd.DateOffset(months=1)
                remaining = [row for row in before['unresolved'] if row != pending]
                count = len(before['orders'])
                assert settled['orders'][:count] == before['orders']
                credit, sale, tax = settled['orders'][count:]
                quantity = pending['shares']
                for row, side in zip((credit, sale, tax), ('cash_dividend','sell','dividend_tax'), strict=True):
                    assert (row['symbol'], row['side'], row['shares']) == (symbol, side, quantity)
                dividend = cents(terms['cash_per_share'] * quantity)
                withholding = cents(terms['short_tax_per_share'] * quantity)
                assert Decimal(credit['cash_delta']) == dividend
                assert Decimal(tax['cash_delta']) == -withholding
                balance = Decimal(before['cash_at_scheduled_exit_cny']) + Decimal(sale['cash_delta'])
                total = balance + dividend - withholding
                marked = valuation(symbol)
                frame = marked.loc[[previous,due]].copy()
                frame.index = pd.DatetimeIndex(frame.index)
                frame['is_suspended'] = False
                frame['is_st'] = state['reason'] is not None or state['provider_risk_member']
                assert not opening_guard(frame, pd.Timestamp(due), pd.Timestamp(previous), 'sell')

                trade_only = dict(before, orders=[*before['orders'], sale], unresolved=remaining,
                                  cash_at_scheduled_exit_cny=str(balance),
                                  net_pnl_cny=None if remaining else str(balance-principal))
                if before.get('unresolved_close_mark_cny') is not None:
                    removed = cents(Decimal(str(marked.at[due,'raw_close'])) * quantity)
                    trade_only['unresolved_close_mark_cny'] = str(Decimal(before['unresolved_close_mark_cny']) - removed)
                audit_scenario(trade_only, entry, due, days[days.index(entry)-1], previous, valuation, principal,
                               exit_halts, entry_suspensions, prior_suspensions)
                expected_row = dict(trade_only, orders=[*before['orders'], credit, sale, tax],
                                    cash_at_scheduled_exit_cny=str(total),
                                    net_pnl_cny=None if remaining else str(total-principal))
                assert settled == expected_row
                resolved += 1
    assert cash['cash_positions_resolved'] == resolved
    return cash, resolved
