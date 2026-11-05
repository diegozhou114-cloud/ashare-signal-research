"""Raw-price order fixtures through the v7 physical-share ledger.

This validates accounting on fixed historical exposures, not portfolio sizing,
fillability, complete corporate actions, or model performance.
"""
from decimal import Decimal

import pandas as pd

from asr_settlement_v7_scenarios import scenario_fees
from cash_settlement import money, number
from settlement_v7 import DailyNetCashLedger


def require_model_qualification(evidence):
    required=['complete_event_coverage','strict_pit','exit_risk_coverage',
              'all_action_types_supported','historical_fees_verified']
    missing=[key for key in required if evidence.get(key) is not True]
    if missing:raise ValueError('Full physical model replay blocked: '+','.join(missing))


def replay_event_orders(orders,bars,sessions,events,lineages=(),initial_cash=200000,slippage_bps=5):
    """Replay supplied orders, preserving within-day order and tax netting.

    A sell quantity of 'all' disposes of physical shares, never HFQ-rebased shares.
    Fees/rounding are disclosed scenarios; there is no invented broker tax debit.
    Unknown coverage remains a block for model replay even when this fixture passes.
    """
    sessions=pd.DatetimeIndex(sessions)
    orders=pd.DataFrame(orders).copy()
    if orders.empty:raise ValueError('No fixture orders')
    orders['date']=pd.to_datetime(orders.date)
    if not orders.date.isin(sessions).all():raise ValueError('Order outside fixture calendar')
    if number(slippage_bps)<0:raise ValueError('Negative slippage')
    ledger=DailyNetCashLedger(initial_cash,sessions,events,lineages)
    prepared={s:b.set_index('date') if 'date' in b else b for s,b in bars.items()}
    if any(not b.index.is_unique for b in prepared.values()):raise ValueError('Duplicate raw dates')
    groups={d:g for d,g in orders.groupby('date',sort=False)}
    snapshots=[]
    for day in sessions:
        ledger.on_open(day)
        for order in groups.get(day,pd.DataFrame()).itertuples():
            symbol=ledger.active_symbol(order.symbol)
            if symbol not in prepared or day not in prepared[symbol].index:
                raise ValueError('Missing exact raw order bar')
            raw=number(prepared[symbol].at[day,'raw_open'])
            if raw<=0:raise ValueError('Invalid raw open')
            if order.side not in ['buy','sell']:raise ValueError('Invalid order side')
            quantity=order.quantity
            if quantity=='all' and order.side=='sell':
                quantity=ledger.quantities(ledger.physical_lots).get(symbol,0)
            quantity=number(quantity)
            if quantity!=int(quantity):raise ValueError('Noninteger physical shares')
            quantity=int(quantity)
            direction=1 if order.side=='buy' else -1
            price=raw*(1+direction*number(slippage_bps)/10000)
            fees=scenario_fees(day,symbol,quantity,price,order.side)
            getattr(ledger,order.side)(symbol,quantity,price,fees)
        ledger.on_close()
        marks={}
        for symbol,q in ledger.quantities(ledger.physical_lots).items():
            if not q:continue
            if symbol not in prepared or day not in prepared[symbol].index:
                raise ValueError('Missing exact raw closing mark')
            marks[symbol]=prepared[symbol].at[day,'raw_close']
        snapshots.append(ledger.snapshot(marks))
    final=snapshots[-1]
    if any(r['kind']=='tax_debit' for r in ledger.receipts):raise AssertionError('Invented tax debit')
    delta=sum((number(r['cash_delta']) for r in ledger.receipts),Decimal('0'))
    if money(number(initial_cash)+delta)!=number(final['cash']):raise AssertionError('Cash mismatch')
    return dict(status='PASS_FIXED_EXPOSURE_ACCOUNTING_NOT_MODEL_BACKTEST',snapshots=snapshots,
        receipts=ledger.receipts,final_snapshot=final,
        economic_pnl_cny=str(money(number(final['nav_cny'])-number(initial_cash))),
        real_brokerage_reconciliation=False,complete_event_coverage=False,
        qualified_model_win_rate=None,fillability_verified=False)
