# v95: v45 execution unchanged; checkpoint H5 and stop after settled/interrupted.
# v45: v37 executor preserved; explicit implementation-table zero evidence.
"""Registered cash-action stage of a raw-share, single-cash-pool replay.

No training, synthetic quantity rebasing or real brokerage receipts. Unsupported
actions interrupt the exact account; subsequent calendar and signals remain.
"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
import json

import numpy as np
import pandas as pd

from cash_settlement import ZERO, money, number
from derived_rights_settlement_v119 import DerivedRightsLedger as SimulationLedger


def order_fees(date, side, notional):
    """Historical scenario, including explicitly unverified pre-Aug2015 fees."""
    d, value = pd.Timestamp(date), number(notional)
    if side not in ('buy', 'sell') or value <= 0:
        raise ValueError('Invalid order')
    commission = max(Decimal('5'), money(value*Decimal('.0003')))
    transfer = money(value*(Decimal('.00001') if d >= pd.Timestamp('2022-04-29') else Decimal('.00002')))
    stamp = money(value*(Decimal('.0005') if d >= pd.Timestamp('2023-08-28') else Decimal('.001'))) if side == 'sell' else ZERO
    return dict(commission=commission, transfer=transfer, stamp=stamp, total=commission+transfer+stamp,
                pre2015_transfer_unverified_scenario=d < pd.Timestamp('2015-08-01'))


def positive(value):
    return pd.notna(value) and np.isfinite(float(value)) and float(value) > 0


def opening_guard(frame, day, previous, side):
    """Exact dated observations only. Never inspect today's high/low/volume."""
    if day not in frame.index:
        return 'MISSING_CURRENT_BAR'
    r = frame.loc[day]
    # source_row_valid uses this day's high/low/amount and is unavailable at
    # the opening auction. Only dated opening/status observations may gate it.
    if pd.isna(r.get('is_suspended')) or bool(r['is_suspended']):
        return 'SUSPENDED_OR_UNKNOWN'
    if not positive(r.raw_open):
        return 'MISSING_RAW_OPEN'
    if side == 'buy':
        pit = r.get('pit_eligible')
        if (not bool(r.get('candidate_interval', False)) or r.get('is_st') != False or
                (pd.notna(pit) and not bool(pit))):
            return 'ENTRY_INELIGIBLE'
    explicit = all(positive(r.get(k)) for k in ('limit_up', 'limit_down', 'limit_reference'))
    if explicit:
        if side == 'buy' and r.raw_open >= r.limit_up-1e-8:
            return 'LIMIT_UP'
        if side == 'sell' and r.raw_open <= r.limit_down+1e-8:
            return 'LIMIT_DOWN'
    if previous is None or previous not in frame.index:
        return 'MISSING_PREVIOUS_SESSION'
    prior = frame.loc[previous]
    if not positive(prior.close) or not positive(r.open):
        return 'MISSING_ADJUSTED_GAP'
    # Adjusted opening gap avoids mistaking an ordinary cash ex-date for a crash.
    gap = r.open/prior.close-1
    pct = r.get('limit_pct')
    if positive(pct):
        threshold = float(pct)-.002
    elif pd.isna(r.get('is_st')):
        threshold = .048
    else:
        threshold = .048 if bool(r.is_st) else .098
    if (side == 'buy' and gap >= threshold) or (side == 'sell' and gap <= -threshold):
        return 'DIRECTIONAL_OPENING_GAP'
    return ''


def buy_quantity(date, price, budget):
    p, budget = number(price), money(budget)
    q = max(0, int(budget/p)//100*100)
    while q and money(p*q+order_fees(date, 'buy', p*q)['total']) > budget:
        q -= 100
    return q


def rank_signals(scores, strategy, sessions):
    eligible = scores[scores.date.isin(sessions[::5]) & scores[strategy].notna()]
    result = eligible.sort_values(['date', strategy, 'symbol'], ascending=[True, False, True]).groupby('date').head(20).copy()
    result['rank'] = result.groupby('date').cumcount()+1
    return result[['date', 'symbol', strategy, 'rank']].rename(columns={strategy: 'score'})


class PhysicalReplay:
    def __init__(self, sessions, scores, strategy, slippage_bps, frames, catalog, cash_events,
                 factor_observations=(), mixed_events=()):
        self.sessions = pd.DatetimeIndex(sessions)
        self.signals = rank_signals(scores, strategy, self.sessions)
        self.strategy, self.bps, self.frames = strategy, slippage_bps, frames
        self.events = {(e['symbol'], e['ex_date']): e for e in list(cash_events)+list(mixed_events)
                       if pd.Timestamp(e['record_date']) >= self.sessions[0]}
        self.ledger = SimulationLedger('200000', self.sessions,
            [e for e in self.events.values() if not e.get('literal_mixed_coefficients')],
            [e for e in self.events.values() if e.get('literal_mixed_coefficients')])
        self.by_ex, self.by_record, self.unmapped = defaultdict(list), defaultdict(list), defaultdict(list)
        self.catalog = catalog
        for r in catalog.to_dict('records'):
            key = (r['symbol'], str(r['ex_date']))
            e = self.events.get(key)
            r = dict(r, supported=e is not None)
            self.by_ex[pd.Timestamp(r['ex_date'])].append(r)
            # An adapter has validated primary record dates; other catalog dates
            # are certain only when the existing primary-date flag says so.
            primary_date = (e is not None or r.get('record_date_primary_verified', False) == True or
                            r.get('record_date_primary_verified_v12', False) == True)
            if pd.notna(r.get('record_date')) and primary_date:
                self.by_record[pd.Timestamp(r['record_date'])].append(r)
        for r in factor_observations:
            if not r['catalog_mapped']:
                self.unmapped[pd.Timestamp(r['observed_date'])].append(r)
        self.active, self.batches, self.orders, self.equity = {}, [], [], []
        self.closing_history = defaultdict(list)
        self.previous_action = {}
        self.interruption = None
        self.candidates = []
        self.h5_state = None
        self.terminal_reason = None

    def interrupt(self, day, clock, reason, **details):
        if self.interruption is None:
            self.interruption = dict(date=str(day.date()), clock=clock, reason=reason, **details)

    def possible_holding(self, symbol, day):
        lower = self.previous_action.get(symbol, self.sessions[0]-pd.Timedelta(days=1))
        return any(lower <= d < day and q > 0 for d, q in self.closing_history[symbol])

    def action_guard(self, day, clock):
        scope = self.ledger.scope_guard(day, clock)
        if scope:
            self.interrupt(day, clock, **scope)
            return
        quantities = self.ledger.quantities(self.ledger.physical_lots)
        if clock == 'PRE_OPEN':
            for r in self.by_ex.get(day, []):
                symbol = r['symbol']
                event = self.events.get((symbol, r['ex_date']))
                if not r['supported']:
                    certain = ((r.get('record_date_primary_verified', False) == True or
                                r.get('record_date_primary_verified_v12', False) == True) and pd.notna(r.get('record_date')))
                    if certain:
                        entitled = any(d == pd.Timestamp(r['record_date']) and q > 0 for d, q in self.closing_history[symbol])
                    else:
                        entitled = self.possible_holding(symbol, day) or quantities.get(symbol, 0) > 0
                    if entitled:
                        self.interrupt(day, clock, 'UNSUPPORTED_OR_UNKNOWN_ACTION' if certain else 'RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT',
                            symbol=symbol, ex_date=r['ex_date'], record_date=None if pd.isna(r.get('record_date')) else r['record_date'],
                            action_type=r.get('action_type_v13', 'unknown'),
                            possible_holding_since=str(self.previous_action.get(symbol, self.sessions[0]).date()))
                        return
                self.previous_action[symbol] = day
            for r in self.unmapped.get(day, []):
                if quantities.get(r['symbol'], 0) or self.possible_holding(r['symbol'], day):
                    self.interrupt(day, clock, 'UNCATALOGED_MATERIAL_FACTOR_CHANGE', **r)
                    return
        else:
            for r in self.by_record.get(day, []):
                if not r['supported'] and quantities.get(r['symbol'], 0):
                    self.interrupt(day, clock, 'UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE',
                        symbol=r['symbol'], record_date=str(day.date()), ex_date=r['ex_date'])
                    return

    def row(self, symbol, day):
        f = self.frames[symbol]
        return f.loc[day] if day in f.index else None

    def mark(self, day, side):
        marks, stale = {}, []
        for symbol, qty in self.ledger.quantities(self.ledger.physical_lots).items():
            if not qty:
                continue
            f = self.frames[symbol]
            dates = f.index[f.index <= day]
            if not len(dates):
                self.interrupt(day, 'MARK', 'MISSING_RAW_MARK', symbol=symbol)
                return None, stale
            quoted = dates[-1]
            price = f.at[quoted, 'raw_'+side] if quoted == day else f.at[quoted, 'raw_close']
            if not positive(price):
                self.interrupt(day, 'MARK', 'INVALID_RAW_MARK', symbol=symbol)
                return None, stale
            marks[symbol] = price
            if quoted < day:
                stale.append(dict(symbol=symbol, last_quote=str(quoted.date()), calendar_age_days=(day-quoted).days))
        return marks, stale

    def instruction(self, day, symbol, side, quantity, reason='', **extra):
        self.orders.append(dict(date=str(day.date()), symbol=symbol, side=side, filled_qty=quantity,
            status='FILLED' if quantity else 'BLOCKED', reason=reason, **extra))

    def run(self):
        decisions = {d: g for d, g in self.signals.groupby('date')}
        for i, day in enumerate(self.sessions):
            candidate_start = len(self.candidates)
            previous = self.sessions[i-1] if i else None
            picks = decisions.get(previous, pd.DataFrame())
            if self.interruption is None:
                self.action_guard(day, 'PRE_OPEN')
            if self.interruption is None:
                self.ledger.on_open(day)
                for credit in self.ledger.new_credits:
                    batch = self.active[credit['symbol']]
                    assert batch['batch_id'] == credit['economic_batch_id']
                    batch['remaining_qty'] += credit['quantity']
                capacity = {}

                def remaining(symbol):
                    if symbol not in capacity:
                        f = self.frames[symbol]
                        capacity[symbol] = (number(f.at[previous, 'amount'])*Decimal('.01')
                            if previous is not None and previous in f.index and positive(f.at[previous, 'amount']) else ZERO)
                    return capacity[symbol]

                for symbol, batch in list(self.active.items()):
                    if i < batch['due_index']:
                        continue
                    f = self.frames[symbol]
                    reason = opening_guard(f, day, previous, 'sell')
                    if reason:
                        self.instruction(day, symbol, 'sell', 0, reason, batch_id=batch['batch_id'])
                        continue
                    price = number(f.at[day, 'raw_open'])*(1-number(self.bps)/10000)
                    sellable = sum(l['quantity'] for l in self.ledger.physical_lots
                                   if l['symbol'] == symbol and self.ledger.sellable(l, day))
                    raw = number(f.at[day, 'raw_open'])
                    cap = int(remaining(symbol)/raw)
                    qty = min(batch['remaining_qty'], sellable, cap)
                    if qty != batch['remaining_qty']:
                        if self.ledger.mixed_position(symbol):
                            self.interrupt(day, 'OPEN_SELL', 'MIXED_PARTIAL_LIQUIDATION_UNSUPPORTED', symbol=symbol)
                            break
                        qty = qty//100*100
                    if not qty:
                        self.instruction(day, symbol, 'sell', 0, 'T1_OR_TRAILING_CAPACITY', batch_id=batch['batch_id'])
                        continue
                    fees = order_fees(day, 'sell', price*qty)
                    self.ledger.sell(symbol, qty, price, fees['total'])
                    capacity[symbol] -= raw*qty
                    batch['remaining_qty'] -= qty
                    batch['sale_proceeds'] += money(price*qty-fees['total'])
                    batch['trading_fees'] += fees['total']
                    self.instruction(day, symbol, 'sell', qty, batch_id=batch['batch_id'], price=str(price),
                        notional=str(money(price*qty)), fees=str(fees['total']), cash_after=str(self.ledger.cash))
                    if batch['remaining_qty'] == 0:
                        batch['exit_date'] = str(day.date())
                        del self.active[symbol]
                marks, _ = self.mark(day, 'open')
                if self.interruption is None:
                    # Opening mark after exits; receivables/reserves are not spendable.
                    stock = sum((number(marks[s])*q for s, q in self.ledger.quantities(self.ledger.physical_lots).items() if q), ZERO)
                    receivable = sum((c['net_cash'] for c in self.ledger.claims if c['active'] and not c['paid']), ZERO)
                    nav = self.ledger.cash+stock+receivable-self.ledger.tax_reserve()
                    target = money(max(ZERO, nav)*Decimal('.05'))
                    for pick in picks.itertuples():
                        if pick.symbol in self.ledger.mixed_sold_today:
                            self.interrupt(day, 'OPEN_BUY', 'MIXED_SAME_DAY_REBUY_UNSUPPORTED', symbol=pick.symbol)
                            break
                        reason = ''
                        if pick.symbol in self.active:
                            reason = 'EXISTING_BATCH'
                        elif len(self.active) >= 20:
                            reason = 'MAX20_HOLDINGS'
                        else:
                            reason = opening_guard(self.frames[pick.symbol], day, previous, 'buy')
                        if reason:
                            self.candidates.append(dict(signal_date=str(previous.date()), entry_date=str(day.date()), symbol=pick.symbol,
                                rank=pick.rank, score=pick.score, status=reason))
                            self.instruction(day, pick.symbol, 'buy', 0, reason)
                            continue
                        raw = number(self.frames[pick.symbol].at[day, 'raw_open'])
                        price = raw*(1+number(self.bps)/10000)
                        budget = min(target, self.ledger.available_cash())
                        qty = min(buy_quantity(day, price, budget), int(remaining(pick.symbol)/raw)//100*100)
                        if not qty:
                            self.candidates.append(dict(signal_date=str(previous.date()), entry_date=str(day.date()), symbol=pick.symbol,
                                rank=pick.rank, score=pick.score, status='CASH_LOT_OR_CAPACITY'))
                            self.instruction(day, pick.symbol, 'buy', 0, 'CASH_LOT_OR_CAPACITY')
                            continue
                        fees = order_fees(day, 'buy', price*qty)
                        self.ledger.buy(pick.symbol, qty, price, fees['total'])
                        capacity[pick.symbol] -= raw*qty
                        batch = dict(batch_id=f'{self.strategy}_{self.bps}_{len(self.batches):06d}', symbol=pick.symbol,
                            signal_date=str(previous.date()), entry_date=str(day.date()), due_index=i+5,
                            bought_qty=qty, remaining_qty=qty, entry_cost=money(price*qty+fees['total']),
                            sale_proceeds=ZERO, trading_fees=fees['total'], exit_date=None)
                        self.batches.append(batch)
                        self.active[pick.symbol] = batch
                        self.candidates.append(dict(signal_date=str(previous.date()), entry_date=str(day.date()), symbol=pick.symbol,
                            rank=pick.rank, score=pick.score, status='EXECUTED', batch_id=batch['batch_id']))
                        self.instruction(day, pick.symbol, 'buy', qty, batch_id=batch['batch_id'], price=str(price),
                            notional=str(money(price*qty)), fees=str(fees['total']), cash_after=str(self.ledger.cash))
                    self.action_guard(day, 'RECORD_CLOSE')
                if self.interruption is None:
                    n = len(self.ledger.claims)
                    self.ledger.on_close()
                    for c in self.ledger.claims[n:]:
                        c['economic_batch_id'] = self.active[c['event']['symbol']]['batch_id']
                    self.ledger.simulate_tax_debit()
                    for symbol, qty in self.ledger.quantities(self.ledger.physical_lots).items():
                        if qty:
                            self.closing_history[symbol].append((day, qty))
                    marks, stale = self.mark(day, 'close')
                    if self.interruption is None:
                        snap = self.ledger.snapshot(marks)
                        snap.update(state='KNOWN_DIAGNOSTIC', stale_marks_json=json.dumps(stale),
                            overdue_batches=sum(i >= b['due_index'] for b in self.active.values()),
                            zero_stock_recovery_stress_cny=str(money(number(snap['nav_cny'])-number(snap['stock_value']))))
                        self.equity.append(snap)
            if self.interruption is not None:
                self.equity.append(dict(date=str(day.date()), state='UNRESOLVED', cash=None, available_cash=None,
                    nav_cny=None, stock_value=None, dividend_receivable=None, dividend_tax_reserve=None,
                    physical_shares=None, tax_shares=None))
                # If interrupted during today's processing, preserve actual prefix
                # orders but mark any candidate not already handled as unexecuted.
                handled = {(r['entry_date'], r['symbol']) for r in self.candidates[candidate_start:] if r['entry_date'] == str(day.date())}
                for pick in picks.itertuples():
                    if (str(day.date()), pick.symbol) not in handled:
                        self.candidates.append(dict(signal_date=str(previous.date()), entry_date=str(day.date()), symbol=pick.symbol,
                            rank=pick.rank, score=pick.score, status='NOT_EXECUTED_ACCOUNT_STATE_UNRESOLVED'))
            # Preserve the original H5 state before processing any later day.
            if i == 6:
                self.h5_state = deepcopy(dict(cash=self.ledger.cash,
                    physical_lots=self.ledger.physical_lots, tax_lots=self.ledger.tax_lots,
                    claims=self.ledger.claims, batches=self.batches,
                    receipt_count=len(self.ledger.receipts), closed=self.ledger.closed,
                    ledger_day=self.ledger.day))
            if i >= 6:
                position = sum(self.ledger.quantities(self.ledger.physical_lots).values())
                pending = any(not c['active'] or not c['paid'] or c['remaining_qty'] or
                    c['locked_tax'] != c['tax_paid'] for c in self.ledger.claims)
                if self.interruption is not None or not position and not pending:
                    self.terminal_reason = ('KNOWN_STATE_INTERRUPTED' if self.interruption is not None
                                            else 'PHYSICAL_POSITION_AND_KNOWN_CLAIMS_SETTLED')
                    self.sessions = self.sessions[:i+1]
                    break
        # The final scheduled signal has no next benchmark open in this horizon.
        for pick in decisions.get(self.sessions[-1], pd.DataFrame()).itertuples():
            self.candidates.append(dict(signal_date=str(self.sessions[-1].date()), entry_date=None, symbol=pick.symbol,
                rank=pick.rank, score=pick.score, status='NO_NEXT_SESSION'))
        batches = []
        for b in self.batches:
            claims = [c for c in self.ledger.claims if c.get('economic_batch_id') == b['batch_id']]
            impacted = (self.interruption is not None and b['symbol'] == self.interruption.get('symbol') and
                pd.Timestamp(b['entry_date']) <= pd.Timestamp(self.interruption['date']) and
                (b['exit_date'] is None or pd.Timestamp(b['exit_date']) >= pd.Timestamp(
                    self.interruption.get('possible_holding_since', self.interruption.get('record_date') or self.interruption['date']))))
            resolved = not impacted and b['remaining_qty'] == 0 and all(c['remaining_qty'] == 0 for c in claims)
            dividend = sum((c['net_cash']-c['locked_tax'] for c in claims), ZERO)
            pnl = money(b['sale_proceeds']-b['entry_cost']+dividend) if resolved else None
            batches.append(dict(b, entry_cost=str(b['entry_cost']), sale_proceeds=str(b['sale_proceeds']),
                trading_fees=str(b['trading_fees']), attributed_event_claims=len(claims),
                state='UNRESOLVED_ACTION_EXPOSURE' if impacted else ('RESOLVED_CLOSED_PREFIX' if resolved else 'OPEN_OR_TAX_UNRESOLVED_PREFIX'),
                net_pnl_cny=str(pnl) if pnl is not None else None,
                net_win=(pnl > 0) if pnl is not None else None))
        equity = pd.DataFrame(self.equity)
        assert len(equity) == len(self.sessions) and equity.date.is_unique
        resolved = [b for b in batches if b['net_pnl_cny'] is not None]
        summary = dict(strategy=self.strategy, slippage_bps=self.bps, initial_cash_cny='200000',
            full_calendar_rows=len(equity), known_calendar_rows=int(equity.state.eq('KNOWN_DIAGNOSTIC').sum()),
            unresolved_calendar_rows=int(equity.state.eq('UNRESOLVED').sum()), first_interruption=self.interruption,
            scheduled_signal_sessions=self.signals.date.nunique(), candidate_rows=len(self.signals),
            candidate_rows_preserved=len(self.candidates), actual_fills=sum(o['filled_qty'] > 0 for o in self.orders),
            opened_batches=len(batches), physically_closed_batches=sum(b['remaining_qty'] == 0 for b in batches),
            financially_resolved_closed_prefix_batches=len(resolved), unresolved_or_open_prefix_batches=len(batches)-len(resolved),
            prefix_net_wins=sum(b['net_win'] for b in resolved),
            resolved_closed_prefix_win_rate=sum(b['net_win'] for b in resolved)/len(resolved) if resolved else None,
            whole_history_win_rate=None, qualified_win_rate=None, comparison_status='NOT_COMPARABLE_UNRESOLVED_FULL_HISTORY',
            known_prefix_is_not_whole_model=True, broker_reconciled=False)
        return summary, equity, pd.DataFrame(self.orders), pd.DataFrame(batches), pd.DataFrame(self.candidates)
