"""Primary-backed event arithmetic; never a new ASR return/win-rate backtest."""
import json
from decimal import Decimal
from pathlib import Path
import urllib.request

import pandas as pd

from asr_reference_ingest import dump, sha
from cash_settlement import CashDividendLedger, money, number
from execution_v3 import _Account, _config

ROOT=Path(__file__).resolve().parent


def fees(q, p, side):
    """Explicit scenario rates, NOT a verified broker/historical fee schedule."""
    notional=money(number(q)*number(p))
    return (money(max(Decimal('5'),notional*Decimal('.0003')))+
            money(notional*Decimal('.00001'))+
            (money(notional*Decimal('.0005')) if side=='sell' else Decimal('0')))


def run():
    event_path=ROOT/'research/asr_v6_verified_cash_event.json'
    event=json.loads(event_path.read_text())
    data=ROOT/'data_research/asr_v6'
    data.mkdir(exist_ok=True)
    primary=data/'cmb_2024_primary.pdf'
    if not primary.exists():
        with urllib.request.urlopen(event['primary_url'],timeout=20) as response:
            primary.write_bytes(response.read())
    if sha(primary)!=event['primary_sha256']:raise ValueError('Primary PDF changed')
    original=ROOT/'data_research/time_extension_v4'
    manifest=json.loads((original/'manifest.json').read_text())
    path=original/'bars/sh600036.csv'
    if sha(path)!=manifest['files'][path.name]:raise ValueError('Original raw bars changed')
    frame=pd.read_csv(path,parse_dates=['date']).set_index('date')
    bench_path=original/'bars/sh000300.csv'
    if sha(bench_path)!=manifest['files'][bench_path.name]:raise ValueError('Benchmark calendar changed')
    benchmark=pd.read_csv(bench_path,parse_dates=['date'])
    sessions=pd.DatetimeIndex(benchmark.loc[benchmark.date.between('2024-07-08','2024-07-15'),'date'])
    output=ROOT/'reports_v3/asr_v6';output.mkdir(exist_ok=True)
    results=[]
    for cost in ['assumed_fee_scenario']:
        book=CashDividendLedger(200000,sessions,[event])
        old=_Account(_config(dict(initial_cash=200000,commission_rate=.0003,
                      min_commission=5,transfer_rate=.00001,
                      slippage_bps=0)))
        snapshots=[];old_snapshots=[];old_orders=[];total_fees=Decimal('0')
        for i,day in enumerate(sessions):
            row=frame.loc[day]
            book.on_open(day)
            old.rebase(event['symbol'],float(row.adjust_factor))
            if i==0:
                f=fees(1000,row.raw_open,'buy')
                book.buy(event['symbol'],1000,row.raw_open,f);total_fees+=f
                old_orders.append(old.trade(event['symbol'],'buy',1000,float(row.raw_open),float(row.adjust_factor),day))
            if i==len(sessions)-1:
                f=fees(1000,row.raw_open,'sell')
                book.sell(event['symbol'],1000,row.raw_open,f);total_fees+=f
                old_orders.append(old.trade(event['symbol'],'sell',old.positions[event['symbol']].quantity,
                                      float(row.raw_open),float(row.adjust_factor),day))
            book.on_close()
            snapshots.append(book.snapshot({event['symbol']:row.raw_close}))
            if event['symbol'] in old.positions:old.positions[event['symbol']].mark=float(row.raw_close)
            old_snapshots.append(dict(date=str(day.date()),synthetic_quantity=old.positions[event['symbol']].quantity
                if event['symbol'] in old.positions else 0,synthetic_cash=old.cash,synthetic_equity=old.value()))
        # Independently derived cash/entitlement expectations; no ledger helper.
        gross=Decimal('1972.00');tax=Decimal('394.40')
        expected_cash=Decimal('200000')-Decimal('33850')+Decimal('34000')+gross-total_fees
        last=snapshots[-1]
        assert Decimal(last['cash'])==expected_cash
        assert Decimal(last['dividend_tax_reserve'])==tax
        assert Decimal(last['nav_cny'])==expected_cash-tax
        assert all(s['physical_shares'][event['symbol']]==1000 for s in snapshots[:-1])
        assert last['physical_shares'][event['symbol']]==0
        assert not any(r['kind']=='tax_debit' for r in book.receipts)
        assert sum(Decimal(r['cash_delta']) for r in book.receipts)+Decimal('200000')==expected_cash
        ex_index=sessions.get_loc(pd.Timestamp(event['ex_date']))
        synthetic_extra=old_snapshots[ex_index]['synthetic_quantity']-1000
        for order in old_orders:order['date']=str(order['date'].date())
        results.append(dict(name=cost,initial_cash_cny=200000,buy_date='2024-07-08',sell_date='2024-07-15',
             quantity=1000,buy_raw_price='33.85',sell_raw_price='34.00',fees_cny=str(total_fees),
             gross_dividend_cny=str(gross),reserved_tax_cny=str(tax),net_dividend_cny=str(gross-tax),
             final_snapshot=last,synthetic_extra_quantity_on_ex_date=synthetic_extra,
             old_synthetic_final_equity=old.value(),old_minus_new_net_equity=old.value()-float(last['nav_cny']),
             snapshots=snapshots,events=book.receipts,old_synthetic_snapshots=old_snapshots,old_synthetic_orders=old_orders,
             independent_cash_share_tax_checks_passed=True,actual_brokerage_reconciliation=False))
    result=dict(name='asr',status='PARTIAL_PRIMARY_BACKED_SETTLEMENT',scenario_count=len(results),
         scenario_selection='Known cash event chosen to verify accounting; not an ASR signal or return benchmark',
         source_sha256=sha(Path(__file__)),ledger_sha256=sha(ROOT/'cash_settlement.py'),
         primary_sha256=sha(primary),verified_event_manifest_sha256=sha(event_path),
         raw_bar_sha256=sha(path),scenarios=results,
         assumptions=['Mainland natural person cash-only dividend','1000-share forced event fixture, not target exposure',
                      'Zero slippage to isolate event arithmetic','Assumed commission0.03%, minimum5CNY; transfer0.001%; sale stamp0.05%; not verified broker rates',
                      'No tax debit date invented; liability reserved, no receipt supplied','No full ASR replay; no new win rate'],
         payment_timing='Official payment date is verified, intraday time is unknown; credit conservatively at session close, never available to that open',
         assumed_fee_rates=dict(commission_rate=.0003,min_commission_cny=5,transfer_rate=.00001,sell_stamp_tax_rate=.0005),
         full_settlement_supported=False,strict_pit_qualified=False,live_trading_approved=False)
    dump(output/'settlement_scenario.json',result)
    print('SETTLEMENT SCENARIOS PASSED',len(results))


if __name__=='__main__':run()
