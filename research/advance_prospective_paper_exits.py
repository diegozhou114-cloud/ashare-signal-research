"""Carry independently audited pending paper sales to the next closing session."""
import argparse
from decimal import Decimal

import pandas as pd

from asr_eastmoney_pairs_v78 import utcnow
from asr_quote_eval_v81 import calendar_extension
from asr_signal_audit_v87 import committed, path, read, sha
from cash_settlement import money, number
from physical_replay_v139 import opening_guard, order_fees
from research.audit_public_paper_cash import audit_cash_overlay
from research.audit_public_paper_ledger import cents
from research.paper_replay_verified_h3 import public_tables
from research.replay_audited_open_pair import public_actions
from research.sealed_audit_inputs import check_sealed_inputs
from run_cash_conservation_v139 import write

STATUS = 'AUDITED_PROSPECTIVE_PAPER_EXIT_CONTINUATION'


def advance_scenario(base, entry, day, previous_day, valuation, prior, entry_valuation, risk, actions, principal):
    if not base['unresolved']:
        return base
    orders = list(base['orders'])
    balance = Decimal(base.get('cash_at_last_exit_attempt_cny', base['cash_at_scheduled_exit_cny']))
    assert balance == principal + sum(Decimal(order.get('cash_delta','0')) for order in orders)
    unresolved, marks = [], []
    cost = Decimal(base['slippage_bps']) / 10000
    for pending in base['unresolved']:
        symbol, quantity = pending['symbol'], pending['shares']
        entitlement_pending = pending['reason'] == 'POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS'
        owned = sum(order['shares'] if order['side']=='buy' else -order['shares'] for order in orders
                    if order['symbol']==symbol and order['side'] in ('buy','sell'))
        assert quantity == owned > 0
        try:
            frame = valuation(symbol)
        except KeyError:
            reason = ('POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS'
                      if entitlement_pending or symbol[2:] in actions else 'CURRENT_EXIT_BAR_UNVERIFIED')
            unresolved.append(dict(pending, reason=reason))
            marks.append(None)
            continue
        original_entry = entry_valuation(symbol).loc[entry]
        assert frame.at[entry,'raw_open'] == original_entry.raw_open
        active = frame.loc[entry:day]
        assert day in active.index and active.adjust_factor.notna().all()
        if entitlement_pending or symbol[2:] in actions or active.adjust_factor.ne(original_entry.adjust_factor).any():
            reason = 'POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS'
        elif previous_day not in frame.index:
            reason = 'MISSING_PREVIOUS_SESSION'
        else:
            try:
                earlier = prior(symbol).loc[previous_day]
            except KeyError:
                unresolved.append(dict(pending, reason='MISSING_PREVIOUS_SESSION'))
                marks.append(money(number(frame.at[day,'raw_close']) * quantity))
                continue
            keys = ['raw_open','raw_close','adjust_factor']
            assert frame.loc[previous_day, keys].equals(earlier[keys])
            opening = frame.loc[[previous_day,day]].copy()
            opening.index = pd.DatetimeIndex(opening.index)
            opening['is_suspended'] = False
            opening['is_st'] = risk[symbol]
            reason = opening_guard(opening, pd.Timestamp(day), pd.Timestamp(previous_day), 'sell')
            capacity = int(number(earlier.amount) * Decimal('.01') / number(frame.at[day,'raw_open']))
            if quantity > capacity:
                reason = reason or 'CAPACITY_LIMIT'
        if reason:
            unresolved.append(dict(pending, reason=reason))
            marks.append(money(number(frame.at[day,'raw_close']) * quantity))
            continue

        gross = number(frame.at[day,'raw_open']) * (1-cost) * quantity
        fees = order_fees(day,'sell',gross)['total']
        proceeds = money(gross - fees)
        # Independently recompute the dated fee components from the verified raw open.
        independent_fee = max(Decimal(5), cents(gross*Decimal('.0003'))) + (
            cents(gross*Decimal('.00001')) + cents(gross*Decimal('.0005')))
        assert day >= '2023-08-28' and fees == independent_fee and proceeds == cents(gross-independent_fee)
        balance += proceeds
        orders.append(dict(symbol=symbol,side='sell',shares=quantity,execution_day=day,
                           fee=str(fees),cash_delta=str(proceeds)))
    assert balance == principal + sum(Decimal(order.get('cash_delta','0')) for order in orders)
    marked = None if any(value is None for value in marks) else str(sum(marks, Decimal(0)))
    return dict(base, orders=orders,unresolved=unresolved,unresolved_close_mark_cny=marked,
                cash_at_last_exit_attempt_cny=str(balance),net_pnl_cny=None if unresolved else str(balance-principal))


def rebuild(protocol):
    committed(protocol)
    spec = read(protocol)
    required = ('opening_accounting','exit_audit','exit_manifest','previous_audit','previous_manifest',
                'actions_wire','actions_receipt')
    assert all(spec[field] in spec['frozen_sha256'] for field in required)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    accounting = spec['opening_accounting']
    committed(accounting)
    audit = read(accounting)
    check_sealed_inputs(audit['report'], audit['frozen_sha256'])
    receipt = read(audit['report'])
    assert receipt['status']=='PASS_INDEPENDENT_OPENING_PAPER_ACCOUNTING'
    assert receipt['protocol_sha256']==sha(accounting)
    paper = read(audit['paper_protocol'])
    base = read(audit['paper_ledger'])
    assert base['protocol_sha256'] == sha(audit['paper_protocol'])
    previous_day = read(paper['exit_audit'])['day']
    cash_overlay = spec.get('cash_overlay')
    if cash_overlay:
        assert cash_overlay in spec['frozen_sha256']
        base, _ = audit_cash_overlay(cash_overlay, audit)
    if prior_protocol := spec.get('prior_continuation'):
        assert prior_protocol in spec['frozen_sha256']
        assert read(prior_protocol).get('cash_overlay') == cash_overlay
        base = verified_continuation(prior_protocol, accounting)
        previous_day = base['last_exit_attempt']
    exit_audit = read(spec['exit_audit'])
    day = exit_audit['day']
    assert day > previous_day and exit_audit['benchmark_sessions'][-2:] == [previous_day,day]
    prior_audit = read(spec['previous_audit'])
    assert prior_audit['day'] == previous_day
    calendar_extension(prior_audit['benchmark_sessions'], exit_audit['benchmark_sessions'][:-1])
    assert exit_audit['status'] == 'SEALED_FOUR_MODEL_BATCH_RANKINGS' and not exit_audit['unknown']
    assert sha(exit_audit['current_universe']) == exit_audit['current_universe_sha256']
    roster = {r['symbol']:r['reason'] is not None or r['provider_risk_member'] for r in read(exit_audit['current_universe'])}
    valuation = public_tables(spec['exit_manifest'], spec['exit_audit'])
    prior = public_tables(spec['previous_manifest'], spec['previous_audit'])
    principal = Decimal(base['principal_cny'])
    cohorts = []
    for original in base['cohorts']:
        entry = original['window']['entry_date']
        if entry in paper.get('entry_manifests', {}):
            entry_valuation = public_tables(paper['entry_manifests'][entry], paper['entry_halt_audits'][entry])
        else:
            entry_valuation = public_tables(paper['prior_manifest'], paper['prior_audit'])
        actions = public_actions(spec['actions_wire'],spec['actions_receipt'],entry,day)
        scenarios = {model:[advance_scenario(row,entry,day,previous_day,valuation,prior,entry_valuation,
                                            roster,actions,principal) for row in group]
                     for model,group in original['scenario_results'].items()}
        cohorts.append(dict(original,scenario_results=scenarios))
    return dict(status=STATUS, protocol_sha256=sha(protocol), opening_accounting=accounting,
                last_exit_attempt=day,principal_cny=base['principal_cny'],cohorts=cohorts)


def verified_continuation(protocol, accounting):
    spec = read(protocol)
    committed(spec['report'])
    report = read(spec['report'])
    assert path(report['opening_accounting']) == path(accounting)
    expected = rebuild(protocol)
    assert {key:value for key,value in report.items() if key!='checked_at'} == expected
    return report


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('protocol')
    args=cli.parse_args()
    result=rebuild(args.protocol)
    write(path(read(args.protocol)['report']),dict(result,checked_at=utcnow()))
