"""Isolated fixed-maturity research ledger. Never used for orders or frozen-model plans.

Strict mode requires explicit PIT eligibility. Diagnostic mode records unknown status
as unknown; it cannot qualify a strategy. Shares use v3's synthetic HFQ rebasing.
"""
import re

import numpy as np
import pandas as pd

from execution_v3 import (_Account, _boolean, _config, _factor_at, _fees,
                          _is_blocked, _mark_account, _positive,
                          _raw_at, _row, _session_index)


def entry_status(frame, date, mode):
    if date not in frame.index:
        return 'missing_signal_bar'
    st = _boolean(frame.at[date, 'is_st']) if 'is_st' in frame else None
    pit = _boolean(frame.at[date, 'pit_eligible']) if 'pit_eligible' in frame else None
    if st is True or pit is False:
        return 'known_ineligible'
    if mode == 'strict' and (st is not False or pit is not True):
        return 'unknown_historical_status'
    return ''


def simulate_batches(pred, prepared, sessions, horizon, config=None, mode='strict'):
    """Buy prior-close top K every h sessions; close each actual batch after h.

    One active batch per name; blocked maturities retry daily. No future-label
    filtering, backfilling missing signals, or forced terminal liquidation.
    `prepared` is the output of execution_v3._prepare, reusable across experiments.
    """
    if horizon not in (1, 3, 5) or mode not in ('strict', 'diagnostic'):
        raise ValueError('Invalid research horizon/mode')
    c = _config(dict(initial_cash=200000., gross_exposure=1.,
                     max_position_weight=.05, top_k=20) | (config or {}))
    # The research clock is fixed by the label horizon, not v3's default five.
    c['rebalance_every'] = horizon
    sessions = _session_index(sessions)
    p = pred[['date', 'symbol', 'score']].copy()
    p['date'] = pd.to_datetime(p.date)
    if p.duplicated(['date', 'symbol']).any() or not p.date.isin(sessions).all():
        raise ValueError('Duplicate predictions or signals outside calendar')
    groups = {d: g for d, g in p.groupby('date')}
    anchor = sessions.get_loc(p.date.min()) if len(p) else 0
    account = _Account(c)
    active, batches, orders, equity = {}, [], [], []
    max_buy_exposure = 0.
    for i, d in enumerate(sessions):
        prev = sessions[i-1] if i else None
        _mark_account(account, prepared, d, prev, side='open')
        capacities = {}

        def capacity(s):
            if s not in capacities:
                f = prepared[s]
                amount = _row(f, prev, 'amount') if prev is not None else np.nan
                raw = _raw_at(f, d, 'open') if d in f.index else None
                capacities[s] = float(amount)*c['max_participation']/raw if _positive(amount) and raw else 0.
            return capacities[s]

        def execute(s, side, qty, batch_id):
            f = prepared[s]
            reason = _is_blocked(f, d, side, prev, c)
            if reason:
                rec = dict(date=d, symbol=s, side=side, requested_qty=qty,
                           filled_qty=0., status='blocked', reason=reason,
                           notional=0., commission=0., transfer_fee=0., stamp_tax=0.)
            else:
                rec = account.trade(s, side, qty, _raw_at(f, d, 'open'),
                                    _factor_at(f, d), d, capacity(s))
                capacities[s] = max(0., capacity(s)-rec['filled_qty'])
            rec['batch_id'] = batch_id
            orders.append(rec)
            return rec

        for s, b in list(active.items()):
            if i < b['due_index']:
                continue
            rec = execute(s, 'sell', account.positions[s].quantity, b['batch_id'])
            b['exit_proceeds'] += rec['notional']-sum(rec[k] for k in ('commission', 'transfer_fee', 'stamp_tax'))
            if s not in account.positions:
                b.update(exit_date=d, closed=True, pnl=b['exit_proceeds']-b['entry_cost'])
                b['net_return'] = b['pnl']/b['entry_cost']
                del active[s]

        if prev in groups and (i-1-anchor) % horizon == 0:
            day = groups[prev]
            selected = day[np.isfinite(day.score)].sort_values(['score', 'symbol'], ascending=[False, True]).head(c['top_k'])
            # Same target per slot even if few candidates pass: unfilled slots stay cash.
            slot = min(c['gross_exposure']/c['top_k'], c['max_position_weight'])
            target_value = account.value()*slot
            for s in selected.symbol:
                if not re.fullmatch(r'(sh60[0135]\d{3}|sz00[0123]\d{3})', s):
                    raise ValueError('Non-main-board A-share: '+s)
                if s in active:
                    continue
                f = prepared[s]
                reason = entry_status(f, prev, mode) or entry_status(f, d, mode)
                if reason:
                    orders.append(dict(date=d, symbol=s, side='buy', filled_qty=0., status='blocked', reason=reason))
                    continue
                raw = _raw_at(f, d, 'open') if d in f.index else None
                if raw is None:
                    orders.append(dict(date=d, symbol=s, side='buy', filled_qty=0., status='blocked', reason='missing_current_open'))
                    continue
                nav = account.value()
                held = nav-account.cash
                # Include slippage and fees in post-trade NAV, plus frozen holdings.
                room = max(0., c['gross_exposure']*nav-held)
                px = raw*(1+c['slippage_bps']/10000)
                q = int(min(target_value/raw, room/px, capacity(s))/100)*100
                while q > 0:
                    n, co, tr, _ = _fees(q, px, 'buy', d, c)
                    cost = n+co+tr-q*raw
                    if held+q*raw <= c['gross_exposure']*(nav-cost)+1e-8:
                        break
                    q -= 100
                b_id = len(batches)
                rec = execute(s, 'buy', q, b_id)
                if rec['filled_qty'] <= 0:
                    continue
                b = dict(batch_id=b_id, symbol=s, signal_date=prev, entry_date=d,
                         due_index=i+horizon, due_date=sessions[i+horizon] if i+horizon < len(sessions) else pd.NaT,
                         entry_cost=rec['notional']+rec['commission']+rec['transfer_fee'],
                         exit_proceeds=0., closed=False, pnl=np.nan, net_return=np.nan,
                         historical_status='confirmed' if mode == 'strict' else 'unverified_diagnostic')
                batches.append(b)
                active[s] = b
                exposure = (account.value()-account.cash)/account.value()
                max_buy_exposure = max(max_buy_exposure, exposure)
                assert exposure <= c['gross_exposure']+1e-10
        nav = _mark_account(account, prepared, d, prev, side='close')
        exposure = (nav-account.cash)/nav
        equity.append(dict(date=d, cash=account.cash, equity=nav, nav=nav/c['initial_cash'],
                           exposure=exposure, holdings=len(active)))
    for s, b in active.items():
        value = account.positions[s].quantity*account.positions[s].mark
        b.update(open_value=value, overdue=b['due_index'] <= len(sessions)-1,
                 marked_pnl=b['exit_proceeds']+value-b['entry_cost'],
                 zero_recovery_pnl=b['exit_proceeds']-b['entry_cost'])
    e, o, t = pd.DataFrame(equity), pd.DataFrame(orders), pd.DataFrame(batches)
    if o.empty:
        o=pd.DataFrame(columns=['date','symbol','side','requested_qty','filled_qty','status','reason',
                                'notional','commission','transfer_fee','stamp_tax','batch_id'])
    if t.empty:
        t=pd.DataFrame(columns=['batch_id','symbol','signal_date','entry_date','due_date','exit_date',
                                'entry_cost','exit_proceeds','closed','pnl','net_return'])
        t['closed']=pd.Series(dtype=bool)
    m = batch_metrics(e, o, t, c['gross_exposure'])
    m.update(max_exposure_immediately_after_buy=max_buy_exposure, mode=mode,
             pit_qualified=False, config=c, horizon=horizon)
    return m, e, o, t


def batch_metrics(e, o, t, exposure_limit=1.):
    done = t[t.closed] if len(t) else pd.DataFrame()
    r = done.net_return if len(done) else pd.Series(dtype=float)
    pnl = done.pnl if len(done) else pd.Series(dtype=float)
    gains, losses = r[r > 0], r[r < 0]
    nav = np.r_[1., e.nav.to_numpy()]
    dd = nav/np.maximum.accumulate(nav)-1
    opened = t[~t.closed] if len(t) else pd.DataFrame()
    fees = sum(o[k].fillna(0).sum() for k in ('commission', 'transfer_fee', 'stamp_tax') if k in o)
    slip = ((o.execution_price-o.raw_price).abs()*o.filled_qty).sum() if 'execution_price' in o else 0.
    return dict(closed_batches=len(done), entry_dates=int(t.entry_date.nunique()) if len(t) else 0,
                win_rate=float((r > 0).mean()) if len(r) else None,
                mean_net_return=float(r.mean()) if len(r) else None,
                mean_win=float(gains.mean()) if len(gains) else None,
                mean_loss=float(losses.mean()) if len(losses) else None,
                payoff_ratio=float(-gains.mean()/losses.mean()) if len(gains) and len(losses) else None,
                profit_factor=float(pnl[pnl > 0].sum()/-pnl[pnl < 0].sum()) if (pnl < 0).any() else None,
                cumulative_return=float(nav[-1]-1), max_drawdown=float(dd.min()),
                tail_5pct_net_return=float(r.quantile(.05)) if len(r) else None,
                open_batches=len(opened), overdue_batches=int(opened.overdue.fillna(False).sum()) if len(opened) else 0,
                open_marked_pnl=float(opened.marked_pnl.sum()) if len(opened) else 0.,
                open_zero_recovery_pnl=float(opened.zero_recovery_pnl.sum()) if len(opened) else 0.,
                blocked_orders=int((o.status == 'blocked').sum()) if len(o) else 0,
                blocked_reasons=o.loc[o.status == 'blocked', 'reason'].value_counts().to_dict() if len(o) else {},
                fees_cny=float(fees), slippage_cny=float(slip),
                traded_notional_cny=float(o.notional.fillna(0).sum()) if 'notional' in o else 0.,
                mean_exposure=float(e.exposure.mean()), max_close_exposure=float(e.exposure.max()),
                passive_over_limit_days=int((e.exposure > exposure_limit+1e-8).sum()))
