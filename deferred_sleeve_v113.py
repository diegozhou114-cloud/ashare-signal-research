"""Unchanged v95a input/completeness extraction with source-audited rights ledger."""
from datetime import time as clock_time

import pandas as pd

from asr_net_cohorts_v94 import clean
from cash_settlement import money, number
from physical_replay_v113 import PhysicalReplay


def no_trade_fact(facts, anchor, symbol, day):
    """Only audited primary/supplement episodes; never cover an ambiguous first open."""
    for row in facts.get((anchor,symbol),[]):
        if (row['exit_evidence_origin'] not in ('PRIMARY','SUPPLEMENT') or
                row['exit_scope'] != 'AUDITED_DEFERRED_EXIT_OBSERVATION_ONLY'):
            continue
        start,bound = row['exit_start_date'],row['exit_bound_date']
        if not start or not bound or not start <= day <= bound:
            continue
        if day == start:
            if row['exit_start_precision'] != 'OPEN':
                continue
            if row['exit_start_session_local'] not in ('','OPEN','MORNING_OPEN'):
                continue
            stated_time = row['exit_start_time_local']
            if stated_time:
                try:
                    if clock_time.fromisoformat(stated_time) > clock_time(9,15):
                        continue
                except ValueError:
                    continue
        if day == bound and row['exit_bound_kind'] != 'CONFIRMED_THROUGH_INCLUSIVE':
            continue
        if row['exit_bound_kind'] not in ('RESUMPTION_EXCLUSIVE','CONFIRMED_THROUGH_INCLUSIVE'):
            continue
        return dict(origin=row['exit_evidence_origin'],start=start,bound=bound,
                    bound_kind=row['exit_bound_kind'],claim_id=row['exit_claim_id'],
                    reason='AUDITED_SUSPENSION_PROVES_NO_SALE_NOT_AN_EXECUTABLE_EXIT')
    return None


def execute(sessions, picks, model, bps, frames, catalog, cash, mixed, observations, facts):
    replay = PhysicalReplay(sessions,picks,model,bps,frames,catalog,cash,observations,mixed_events=mixed)
    summary,equity,orders,batches,candidates = replay.run()
    anchor = str(sessions[0].date())
    unknown, explained = [], []
    for pick in replay.signals.itertuples():
        day = sessions[1]; frame = frames[pick.symbol]
        if day not in frame.index:
            unknown.append(dict(symbol=pick.symbol,date=str(day.date()),reason='ENTRY_BAR_MISSING'))
        else:
            row = frame.loc[day]
            if any(pd.isna(row.get(k)) for k in ['is_suspended','is_st','candidate_interval']):
                unknown.append(dict(symbol=pick.symbol,date=str(day.date()),reason='ENTRY_STATUS_UNKNOWN'))
    missing = {'MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION','MISSING_ADJUSTED_GAP'}
    for order in orders.to_dict('records'):
        symbol,day,reason = order['symbol'],order['date'],order['reason']
        check_day = day
        if reason == 'MISSING_PREVIOUS_SESSION':
            i = sessions.get_loc(pd.Timestamp(day)); check_day = str(sessions[i-1].date()) if i else ''
        proof = no_trade_fact(facts,anchor,symbol,check_day) if order['side']=='sell' else None
        if reason in missing:
            if proof and reason in {'MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION'}:
                explained.append(dict(symbol=symbol,date=day,reason=reason,proof=proof))
            else:
                unknown.append(dict(symbol=symbol,date=day,reason=reason))
        if reason=='SUSPENDED_OR_UNKNOWN':
            frame = frames[symbol]
            state = frame.at[pd.Timestamp(day),'is_suspended'] if pd.Timestamp(day) in frame.index else None
            if pd.isna(state) and not proof:
                unknown.append(dict(symbol=symbol,date=day,reason='SUSPENSION_STATUS_UNKNOWN'))
    position = sum(replay.ledger.quantities(replay.ledger.physical_lots).values())
    pending = any(not c['active'] or not c['paid'] or c['remaining_qty'] or c['locked_tax']!=c['tax_paid'] for c in replay.ledger.claims)
    reasons = []
    if replay.interruption is not None: reasons.append('ACCOUNT_INTERRUPTED')
    if unknown: reasons.append('EXECUTION_INPUT_UNRESOLVED')
    if position: reasons.append('POSITION_UNSOLD_AT_TERMINAL_OR_SNAPSHOT')
    if pending: reasons.append('DIVIDEND_OR_TAX_NOT_SETTLED')
    complete = not reasons and equity.state.eq('KNOWN_DIAGNOSTIC').all()
    pnl = money(replay.ledger.cash-number('200000')) if complete else None
    result = dict(signal_date=anchor,model=model,slippage_bps=bps,
                  state='RESOLVED_DEFERRED_RESET_SLEEVE' if complete else 'UNRESOLVED_DEFERRED_RESET_SLEEVE',
                  net_pnl_cny=str(pnl) if pnl is not None else None,net_return=float(pnl/200000) if pnl is not None else None,
                  sleeve_positive=bool(pnl>0) if pnl is not None else None,reasons=reasons,
                  unknown_execution_inputs=unknown,known_suspension_explanations=explained,
                  end_date=str(replay.sessions[-1].date()),observed_sessions=len(replay.sessions),
                  extra_sessions_after_scheduled_H5=len(replay.sessions)-7,
                  terminal_reason=replay.terminal_reason or 'FROZEN_SNAPSHOT_REACHED_WITH_OPEN_STATE',
                  first_interruption=replay.interruption,end_cash_cny=str(replay.ledger.cash),
                  end_physical_shares=position,selected_count=len(replay.signals),fills=summary['actual_fills'],
                  future_entitlement_completeness_certified=False,actual_broker_reconciled=False)
    detail = dict(result=result,h5_state=replay.h5_state,equity=equity.to_dict('records'),
                  orders=orders.to_dict('records'),batches=batches.to_dict('records'),candidates=candidates.to_dict('records'),
                  simulated_journal=replay.ledger.receipts,claims=replay.ledger.claims,
                  physical_lots=replay.ledger.physical_lots,tax_lots=replay.ledger.tax_lots)
    return result,clean(detail)


