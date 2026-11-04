"""Independent A-share daily research simulator; no live-trading claims.

API: metrics, equity, orders = simulate(pred, bars, benchmark, score_col='score',
                                       config=None)
`pred`: date/symbol/score_col, unique per (date,symbol), close-time signals.
`benchmark`: exchange-session DatetimeIndex, or DataFrame with date column or
DatetimeIndex. Only its calendar is used, NEVER its gross index return. Supply
sessions through the desired evaluation end, including the next execution day.
The first prediction session anchors a calendar-based 5-session rebalance cycle.
Only that session's signals execute on the immediately next calendar open;
missing scheduled signals are not backfilled. No terminal fictitious liquidation.

`bars`: {symbol: DataFrame}. date/open/close/amount required. open/close must be
consistent total-return adjusted (prefer HFQ) prices. amount is RAW CNY turnover,
not thousands; optional volume is raw shares and is NEVER used to decide an open
fill. Provide raw_open AND raw_close, OR positive adjust_factor such that
adjusted_price = raw_price * adjust_factor. Missing raw schema raises ValueError;
missing/invalid daily raw open freezes trades. Raw columns take precedence;
positive raw/adjusted/factor observations must agree. Factors must be available
at the open, not retrospectively estimated from the day's close. If raw columns
are supplied, open/raw_open and close/raw_close infer their respective factors.

Optional pre-open fields: is_suspended (boolean), is_st (historical boolean),
limit_pct (e.g. .20), limit_up/limit_down (raw CNY), limit_reference (raw ex-right
reference). No is_st => both sides reject |opening gap| >= 4.8%, unless explicit
limits/limit_pct are available. Known ST uses 5%, otherwise main-board 10%.
Other boards/no-limit IPOs require explicit rules; no board inference is made.
Missing opens or pre-open suspension flag must identify suspensions: a vendor's
carried nonzero open plus only end-of-day volume=0 cannot identify them without
lookahead. Daily high/low/volume/amount NEVER establish today's opening fill;
capacity uses exactly previous calendar session amount, no backfill.

Accounting uses synthetic raw-equivalent shares. At each known factor change,
quantity *= new_factor/old_factor, including each T+1 lot; price mark is divided
by that ratio before new marking. This reproduces adjusted total returns while
using RAW prices for new 100-share purchases and costs. It APPROXIMATES dividend
reinvestment/splits, not actual dividend cash, dividend tax, share-register lots,
or their real payment/settlement dates. Synthetic corporate-action fractions
can be liquidated as a whole residual; these are not executable real shares.
Missing prices retain stale holding marks, never convert frozen positions to
cash. No delisting recovery, queue matching, intraday path, or precise auction
liquidity. Opening-factor input must itself be point-in-time to avoid vendor bias.

Defaults: CNY 1,000,000 hypothetical capital; buy lots 100; T+1; commission
0.03% minimum CNY5 EACH fill; transfer fee 0.001% both sides; sell stamp tax
0.1% before 2023-08-28, then 0.05%; adverse slippage 5bp; max 1% of yesterday
amount per symbol per open (both sides combined). Slipped price is an effective
average, not exchange tick/queue simulation; cash/fees round half-up to cents.
Only scheduled rebalance opens submit orders; blocked orders expire, not retry.

Config keys are the defaults below; unknown keys reject. weighting='topscore'
selects top_k equal-weight names; weighting='equal' selects all same-date finite
score candidates. Both share gross_exposure/max_position_weight. The benchmark
ALWAYS runs all those candidates through the identical engine, dates and costs.
Orders include portfolio=strategy/benchmark and blocked/filled attempts. Equity
includes CNY equity/cash, normalized nav, holdings and corresponding benchmark
columns. Final marks are not liquidation proceeds. Metrics are net of actual
simulated fills only. Example: simulate(pred,bars,calendar,'score',{'top_k':10}).
"""
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
import math
import numpy as np
import pandas as pd

DEFAULTS = dict(initial_cash=1_000_000.0, rebalance_every=5, top_k=10,
                weighting='topscore', gross_exposure=1.0,
                max_position_weight=1.0, max_participation=0.01,
                slippage_bps=5.0, commission_rate=0.0003,
                min_commission=5.0, transfer_rate=0.00001, lot_size=100)


def _positive(x):
    return pd.notna(x) and np.isfinite(x) and x > 0


def _money(x):
    return float(Decimal(str(float(x))).quantize(Decimal('.01'), rounding=ROUND_HALF_UP))


def _config(config):
    c = dict(DEFAULTS)
    if config:
        extra = set(config) - set(c)
        if extra:
            raise ValueError('Unknown config keys: ' + ', '.join(sorted(extra)))
        c.update(config)
    for k in c:
        if k == 'weighting':
            continue
        if not isinstance(c[k], (int, float)) or not np.isfinite(c[k]):
            raise ValueError('Invalid config: ' + k)
    if c['weighting'] not in ('topscore', 'equal'):
        raise ValueError('weighting must be topscore or equal')
    for k in ('initial_cash', 'rebalance_every', 'top_k', 'lot_size'):
        if c[k] <= 0:
            raise ValueError(k + ' must be positive')
    for k in ('rebalance_every', 'top_k', 'lot_size'):
        if int(c[k]) != c[k]:
            raise ValueError(k + ' must be integer')
        c[k] = int(c[k])
    if c['lot_size'] != 100:
        raise ValueError('A-share purchases require lot_size=100')
    for k in ('gross_exposure', 'max_position_weight', 'max_participation'):
        if not 0 < c[k] <= 1:
            raise ValueError(k + ' must lie in (0,1]')
    for k in ('slippage_bps', 'commission_rate', 'min_commission', 'transfer_rate'):
        if c[k] < 0:
            raise ValueError(k + ' must be nonnegative')
    if c['slippage_bps'] >= 10000:
        raise ValueError('slippage_bps must be < 10000')
    c['initial_cash'] = _money(c['initial_cash'])
    return c


def _dates(values):
    result = pd.DatetimeIndex(pd.to_datetime(values))
    if result.tz is not None or result.hasnans or not result.equals(result.normalize()):
        raise ValueError('Dates must be timezone-naive midnight session dates')
    return result


def _frame(frame):
    f = frame.copy()
    ds = _dates(f.pop('date') if 'date' in f else f.index)
    if ds.has_duplicates:
        raise ValueError('Duplicate bar/calendar dates')
    f.index = ds
    return f.sort_index()


def _boolean(value):
    if pd.isna(value):
        return None
    if value in (True, False, 0, 1):
        return bool(value)
    raise ValueError('Status fields must be historical boolean/0/1, not strings')


def _prepare(bars, symbols):
    out = {}
    for symbol in symbols:
        if symbol not in bars:
            raise ValueError('Missing bars for ' + symbol)
        f = _frame(bars[symbol])
        if not {'open', 'close', 'amount'}.issubset(f.columns):
            raise ValueError(symbol + ': open/close/amount required')
        if not all(x in f or 'adjust_factor' in f for x in ('raw_open', 'raw_close')):
            raise ValueError(symbol + ': raw_open/raw_close or adjust_factor required; HFQ is NOT raw')
        for col in ('open', 'close', 'amount', 'raw_open', 'raw_close',
                    'adjust_factor', 'limit_reference', 'limit_up', 'limit_down', 'limit_pct'):
            if col in f:
                f[col] = pd.to_numeric(f[col], errors='raise')
        factor = f['adjust_factor'] if 'adjust_factor' in f else pd.Series(np.nan, index=f.index)
        for side in ('open', 'close'):
            raw = f['raw_' + side].copy() if 'raw_' + side in f else f[side] / factor
            valid = (raw > 0) & (f[side] > 0) & np.isfinite(raw) & np.isfinite(f[side])
            inferred = (f[side] / raw).where(valid)
            both = valid & (factor > 0) & np.isfinite(factor)
            if not np.allclose(inferred[both], factor[both], rtol=1e-6, atol=1e-10):
                raise ValueError(symbol + ': raw/adjusted/factor disagreement')
            f['_raw_' + side] = raw.where(valid)
            f['_factor_' + side] = inferred
        both = f['_factor_open'].notna() & f['_factor_close'].notna()
        if not np.allclose(f.loc[both, '_factor_open'], f.loc[both, '_factor_close'],
                           rtol=1e-6, atol=1e-10):
            raise ValueError(symbol + ': adjusted/raw factor changes intraday')
        for col in ('is_st', 'is_suspended'):
            if col in f:
                f[col] = f[col].map(_boolean)
        out[symbol] = f
    return out


def _fees(quantity, price, side, date, c):
    notional = _money(quantity * price)
    commission = _money(max(c['min_commission'], notional * c['commission_rate']))
    transfer = _money(notional * c['transfer_rate'])
    rate = .0005 if pd.Timestamp(date) >= pd.Timestamp('2023-08-28') else .001
    stamp = _money(notional * rate) if side == 'sell' else 0.0
    return notional, commission, transfer, stamp


@dataclass
class _Position:
    factor: float
    mark: float
    lots: dict = field(default_factory=dict)

    @property
    def quantity(self):
        return sum(self.lots.values())


class _Account:
    """Internal ledger; retained as a small directly testable settlement boundary."""
    def __init__(self, config):
        self.c = config
        self.cash = config['initial_cash']
        self.positions = {}

    def available(self, symbol, date):
        p = self.positions.get(symbol)
        return sum(q for d, q in p.lots.items() if d < pd.Timestamp(date)) if p else 0.0

    def rebase(self, symbol, factor):
        p = self.positions.get(symbol)
        if p and _positive(factor):
            ratio = factor / p.factor
            p.lots = {d: q * ratio for d, q in p.lots.items()}
            p.mark /= ratio
            p.factor = factor

    def value(self):
        return self.cash + sum(p.quantity * p.mark for p in self.positions.values())

    def trade(self, symbol, side, requested, raw_price, factor, date, capacity=math.inf):
        date = pd.Timestamp(date)
        px = raw_price * (1 + (1 if side == 'buy' else -1) * self.c['slippage_bps'] / 10000)
        lot = self.c['lot_size']
        q = 0.0
        reason = 'below_lot_or_capacity'
        if side == 'buy':
            q = math.floor((min(requested, capacity) + 1e-8) / lot) * lot
            affordable = math.floor(self.cash / (px * (1 + self.c['commission_rate'] + self.c['transfer_rate'])) / lot) * lot
            q = min(q, affordable)
            while q > 0:
                n, co, tr, st = _fees(q, px, side, date, self.c)
                if _money(n + co + tr) <= self.cash:
                    break
                q -= lot
            if q <= 0 and requested >= lot and capacity >= lot:
                reason = 'insufficient_cash'
        elif side == 'sell':
            p = self.positions.get(symbol)
            available = self.available(symbol, date)
            if p and available > 1e-8:
                maximum = min(requested, capacity, available, p.quantity)
                # Odd/fractional residual is permitted only when closing ALL shares.
                q = p.quantity if maximum >= p.quantity - 1e-8 else math.floor((maximum + 1e-8) / lot) * lot
                # Tiny sale proceeds must not finance a minimum-fee cash overdraft.
                if q > 0:
                    n, co, tr, st = _fees(q, px, side, date, self.c)
                    if _money(self.cash + n - co - tr - st) < 0:
                        q, reason = 0.0, 'insufficient_cash_for_sell_fees'
            else:
                reason = 't_plus_one'
        else:
            raise ValueError('Unknown side')
        record = dict(date=date, symbol=symbol, side=side, requested_qty=float(requested),
                      filled_qty=float(q), raw_price=raw_price, execution_price=px,
                      status='filled' if q > 0 else 'blocked', reason='' if q > 0 else reason,
                      notional=0.0, commission=0.0, transfer_fee=0.0, stamp_tax=0.0)
        if q > 0:
            n, co, tr, st = _fees(q, px, side, date, self.c)
            if side == 'buy':
                self.cash = _money(self.cash - n - co - tr)
                p = self.positions.setdefault(symbol, _Position(factor, raw_price))
                p.lots[date] = p.lots.get(date, 0.0) + q
            else:
                self.cash = _money(self.cash + n - co - tr - st)
                p = self.positions[symbol]
                remaining = q
                for acquired in sorted(list(p.lots)):
                    if acquired >= date:
                        continue
                    take = min(p.lots[acquired], remaining)
                    p.lots[acquired] -= take
                    remaining -= take
                    if p.lots[acquired] < 1e-8:
                        del p.lots[acquired]
                    if remaining < 1e-8:
                        break
                if p.quantity < 1e-8:
                    del self.positions[symbol]
            record.update(notional=n, commission=co, transfer_fee=tr, stamp_tax=st)
        if self.cash < 0:
            raise AssertionError('Cash overdraft')
        record['cash_after'] = self.cash
        return record


def _session_index(benchmark):
    if isinstance(benchmark, pd.DataFrame):
        vals=benchmark['date'] if 'date' in benchmark else benchmark.index
    else:
        vals=benchmark
    s=_dates(vals)
    if s.has_duplicates: raise ValueError('Duplicate benchmark sessions')
    return s.sort_values().unique()


def _bar_at(f, date):
    if date in f.index: return f.loc[date]
    prior=f.loc[f.index<f.date if False else date]
    return prior.iloc[-1] if len(prior) else None


def _row(f, date, col, default=np.nan):
    if date in f.index and col in f.columns: return f.at[date,col]
    prior=f.loc[f.index<date,col] if col in f.columns else pd.Series(dtype=float)
    return prior.iloc[-1] if len(prior) else default


def _factor_at(f,date):
    for col in ('_factor_open','adjust_factor'):
        if col in f.columns:
            x=_row(f,date,col)
            if _positive(x): return float(x)
    return None


def _raw_at(f,date,side='open'):
    side='open' if side in ('buy','sell') else side
    x=_row(f,date,'_raw_'+side)
    return float(x) if _positive(x) else None


def _adjusted_at(f,date,side='open'):
    x=_row(f,date,side)
    return float(x) if _positive(x) else None


def _is_blocked(f,date,side,prev_date,c):
    if date not in f.index: return 'missing_current_bar'
    if 'is_suspended' in f.columns and _boolean(f.at[date,'is_suspended']) is True: return 'suspended'
    raw=_raw_at(f,date,side)
    if raw is None:return 'missing_raw_open'
    # Explicit historical limit data has priority.
    if 'limit_up' in f.columns and 'limit_down' in f.columns:
        ref=_row(f,date,'limit_reference')
        up=_row(f,date,'limit_up');dn=_row(f,date,'limit_down')
        if _positive(ref) and _positive(up) and _positive(dn):
            if side=='buy' and raw>=up-1e-8:return 'limit_up'
            if side=='sell' and raw<=dn+1e-8:return 'limit_down'
    pct=_row(f,date,'limit_pct')
    isst=_row(f,date,'is_st') if 'is_st' in f.columns else None
    # With no point-in-time ST/limit metadata, reject large gaps rather than assume fillability.
    if not _positive(pct): pct=.05 if isst is True else .10
    prev_raw=_raw_at(f,prev_date,'close') if prev_date is not None else None
    prev_adj=_adjusted_at(f,prev_date,'close') if prev_date is not None else None
    cur_adj=_adjusted_at(f,date,side)
    gap=None
    if prev_adj and cur_adj: gap=cur_adj/prev_adj-1
    elif prev_raw: gap=raw/prev_raw-1
    threshold=.048 if isst is None and 'limit_pct' not in f.columns else float(pct)-.002
    if gap is None:return 'missing_previous_close'
    if side=='buy' and gap>=threshold:return 'limit_or_unknown_gap'
    if side=='sell' and gap<=-threshold:return 'limit_or_unknown_gap'
    return ''


def _mark_account(account, prepared, date, previous, side='close'):
    for s,p in list(account.positions.items()):
        f=prepared[s];fac=_factor_at(f,date)
        if fac is not None:
            account.rebase(s,fac)
        # 开盘下单只能使用当日开盘；缺少当日开盘时沿用已调整的上一估值。
        # 不能通过_raw_at的asof回退取更早的开盘，更不能读取当日收盘。
        mark=_raw_at(f,date,side) if side=='close' or date in f.index else None
        if mark is not None:
            p.mark=float(mark)
    return account.value()


def _target_symbols(pred_day, weighting, top_k):
    x=pred_day.copy();x=x[np.isfinite(pd.to_numeric(x['score'],errors='coerce'))]
    if weighting=='topscore': x=x.sort_values('score',ascending=False).head(top_k)
    else: x=x.sort_values('symbol')
    return x


def _run_account(pred, prepared, sessions, config, portfolio):
    c=config; account=_Account(c); orders=[]; records=[]
    pred=pred.copy();pred['date']=pd.to_datetime(pred['date']).dt.normalize();pred['symbol']=pred.symbol.astype(str)
    signal_days=sorted(pd.Timestamp(x) for x in pred.date.unique())
    # 以第一条可用收盘信号为锚，只在每N个交易日调仓；缺失的计划信号不顺延。
    if signal_days:
        anchor=sessions.get_loc(signal_days[0])
        signal_days=[d for d in signal_days if (sessions.get_loc(d)-anchor)%c['rebalance_every']==0]
    signal_to_exec={d:sessions[sessions>d][0] for d in signal_days if len(sessions[sessions>d])}
    exec_to_signal={v:k for k,v in signal_to_exec.items()}
    first=sessions[0];last=sessions[-1]
    for i,d in enumerate(sessions):
        prev=sessions[i-1] if i else None
        # 标记/复权调整后才交易；开盘缺失或供应商无历史状态时冻结。
        nav_before=_mark_account(account,prepared,d,prev,side='open')
        if d in exec_to_signal:
            sd=exec_to_signal[d];day=pred[pred.date==sd]
            selected=_target_symbols(day,c['weighting'],c['top_k'])
            names=list(selected.symbol)
            if not names: targets={}
            else:
                base=min(c['gross_exposure'],1.0)/len(names)
                targets={s:min(c['max_position_weight'],base) for s in names}
            current=list(account.positions)
            # Keep current synthetic value from raw opening marks; sells first.
            available_capacity={}
            for s in set(current)|set(targets):
                f=prepared.get(s)
                if f is None:continue
                amount=_row(f,prev,'amount') if prev is not None else np.nan
                available_capacity[s]=(float(amount)*c['max_participation']/_raw_at(f,d,'open')) if _positive(amount) and _positive(_raw_at(f,d,'open')) else 0.0
            for s in current:
                f=prepared[s];raw=_raw_at(f,d,'open')
                if raw is None:continue
                reason=_is_blocked(f,d,'sell',prev,c)
                desired=nav_before*targets.get(s,0)/raw
                req=max(0,account.positions[s].quantity-desired)
                if reason:
                    orders.append({'portfolio':portfolio,'date':d,'symbol':s,'side':'sell','requested_qty':req,'filled_qty':0.,'status':'blocked','reason':reason})
                elif req>0:
                    rec=account.trade(s,'sell',req,raw,_factor_at(f,d) or 1.,d,available_capacity.get(s,0.));rec['portfolio']=portfolio;orders.append(rec)
                    available_capacity[s]=max(0.,available_capacity.get(s,0.)-rec.get('filled_qty',0.))
            # Revalue after sells, then buy toward target; never use today's volume.
            nav_after=account.value()
            for s,w in targets.items():
                f=prepared[s];raw=_raw_at(f,d,'open')
                if raw is None:continue
                reason=_is_blocked(f,d,'buy',prev,c)
                desired=nav_after*w/raw;held=account.positions.get(s).quantity if s in account.positions else 0.
                req=max(0,desired-held)
                if reason:
                    if req>0:orders.append({'portfolio':portfolio,'date':d,'symbol':s,'side':'buy','requested_qty':req,'filled_qty':0.,'status':'blocked','reason':reason})
                elif req>0:
                    rec=account.trade(s,'buy',req,raw,_factor_at(f,d) or 1.,d,available_capacity.get(s,0.));rec['portfolio']=portfolio;orders.append(rec)
                    available_capacity[s]=max(0.,available_capacity.get(s,0.)-rec.get('filled_qty',0.))
        # 当日收盘仅在所有开盘委托完成后用于日终净值，非调仓日也要估值。
        nav=_mark_account(account,prepared,d,prev)
        records.append({'date':d,'portfolio':portfolio,'cash':account.cash,'equity':nav,'nav':nav/c['initial_cash'],'holdings':len(account.positions)})
    return pd.DataFrame(records),pd.DataFrame(orders)


def _metrics(eq):
    if eq.empty:return {'sessions':0,'cumulative_return':0.,'annualized_return':0.,'max_drawdown':0.,'sharpe':0.}
    nav=eq.nav.astype(float);ret=nav.pct_change().fillna(0.);dd=nav/nav.cummax()-1.;n=len(nav);std=ret.std()
    return {'sessions':n,'start':str(eq.date.iloc[0].date()),'end':str(eq.date.iloc[-1].date()),'cumulative_return':float(nav.iloc[-1]-1),'annualized_return':float(nav.iloc[-1]**(252/max(n,1))-1),'max_drawdown':float(dd.min()),'sharpe':float(ret.mean()/std*np.sqrt(252)) if std>0 else 0.,'final_cash':float(eq.cash.iloc[-1]),'orders':int(0)}


def simulate(pred,bars,benchmark,score_col='score',config=None):
    c=_config(config);sessions=_session_index(benchmark)
    p=pred.copy()
    if 'date' not in p or 'symbol' not in p or score_col not in p:raise ValueError('pred requires date,symbol,score_col')
    p=p.rename(columns={score_col:'score'});p['date']=pd.to_datetime(p.date).dt.normalize()
    if p[['date','symbol']].duplicated().any():raise ValueError('Duplicate pred date/symbol')
    p=p[p.date.isin(sessions)].copy()
    symbols=sorted(set(p.symbol.astype(str)))
    prepared=_prepare(bars,symbols)
    # The benchmark account uses all finite same-day candidates and the identical engine.
    strategy_c=dict(c,weighting='topscore')
    benchmark_c=dict(c,weighting='equal')
    es,os=_run_account(p,prepared,sessions,strategy_c,'strategy')
    eb,ob=_run_account(p,prepared,sessions,benchmark_c,'benchmark')
    ms=_metrics(es);mb=_metrics(eb);ms['orders']=int(len(os));mb['orders']=int(len(ob))
    eq=es.merge(eb[['date','cash','equity','nav','holdings']],on='date',suffixes=('_strategy','_benchmark'))
    # compatibility aliases: strategy is the primary returned equity/metrics.
    metrics={'strategy':ms,'benchmark':mb,'config':c,'simulation_notes':['benchmark is same-cost equal-weight candidate account, not a gross index return','raw shares/corporate actions use synthetic total-return equivalent; not actual dividend settlement','no PIT historical universe or historical ST status is inferred by this simulator']}
    orders=pd.concat([os,ob],ignore_index=True,sort=False) if not os.empty or not ob.empty else pd.DataFrame()
    return metrics,eq,orders

