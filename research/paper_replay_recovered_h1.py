"""Apply identical paper fills and fees to one pre-entry four-model H1 signal."""
from decimal import Decimal
import socket
import subprocess
import sys
import time

import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, utcnow, write_json
from asr_four_model_forward_v86 import MODELS
from asr_signal_audit_v87 import committed, path, read
from cash_settlement import ZERO, money, number
from physical_replay_v139 import buy_quantity, opening_guard, order_fees

FIELDS = 'date,code,open,high,low,close,volume,amount,tradestatus,isST'
COSTS = (5, 10, 20)
CAPITAL = Decimal('200000')


def load(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(path(file)) == digest, file
    signal = read(spec['signal'])
    selected = {}
    for model in MODELS:
        ranking = signal['rankings'][model]
        assert sha(path(ranking['file'])) == ranking['sha256']
        selected[model] = pd.read_csv(path(ranking['file'])).symbol.head(20).tolist()
    return spec, selected


def collect_worker(protocol):
    import baostock

    spec, selected = load(protocol)
    directory = ROOT / spec['data_directory']
    directory.mkdir(parents=True)
    socket.setdefaulttimeout(5)
    login = baostock.login()
    write_json(directory / 'login.json', dict(error_code=login.error_code, error_message=login.error_msg))
    if login.error_code != '0':
        raise ConnectionError(login.error_msg)
    try:
        symbols = sorted(set().union(*(set(picks) for picks in selected.values())))
        assert len(symbols) == spec['maximum_history_queries']
        for index, symbol in enumerate(symbols):
            if index:
                time.sleep(.25)
            started = utcnow()
            code = symbol[:2] + '.' + symbol[2:]
            result = baostock.query_history_k_data_plus(code, FIELDS, start_date='2026-11-18',
                                                       end_date='2026-11-20', frequency='d', adjustflag='3')
            rows = []
            while result.error_code == '0' and result.next():
                rows.append(result.get_row_data())
            write_json(directory / (symbol + '.json'), dict(symbol=symbol, fields=result.fields,
                error_code=result.error_code, rows=rows, started_at=started, ended_at=utcnow()))
    finally:
        baostock.logout()


def histories(spec, selected):
    sources = {x['symbol']: x for x in read(spec['canonical_sources'])}
    targets = read(spec['quote_targets'])
    assert set().union(*(set(picks) for picks in selected.values())).issubset(targets)
    tables, receipts = {}, {}
    for symbol in sorted(set().union(*(set(picks) for picks in selected.values()))):
        receipt = ROOT / spec['data_directory'] / (symbol + '.json')
        data = read(receipt)
        assert data['symbol'] == symbol and data['fields'] == FIELDS.split(',') and data['error_code'] == '0'
        bars = pd.DataFrame(data['rows'], columns=data['fields'])
        dates = ['2026-11-18', '2026-11-19', '2026-11-20']
        assert bars.code.eq(symbol[:2] + '.' + symbol[2:]).all() and bars.date.tolist() == dates
        assert bars.isST.isin(['0','1']).all() and bars.tradestatus.isin(['0','1']).all()
        canonical = sources[symbol]
        assert sha(path(canonical['bars'])) == canonical['bars_sha256']
        source = pd.read_parquet(path(canonical['bars'])).set_index('date').loc[dates]
        columns = ['open', 'high', 'low', 'close']
        for column in columns:
            assert bars[column].astype(float).tolist() == source['raw_' + column].tolist()
        # Any entitlement indication during the trade makes stock/cash settlement unresolved.
        action = source.adjust_factor.iloc[-1] != source.adjust_factor.iloc[-2]
        bars['is_suspended'] = bars.tradestatus.eq('0')
        bars['is_st'] = bars.isST.eq('1')
        bars['candidate_interval'] = True
        bars['raw_open'] = source.raw_open.to_numpy()
        bars['open'] = source.open.to_numpy()
        bars['close'] = source.close.to_numpy()
        bars['amount'] = pd.to_numeric(bars.amount, errors='raise')
        # This is the same conservative adjusted opening-gap rule as the H5 study.
        bars = bars.set_index('date')
        bars.index = pd.to_datetime(bars.index)
        tables[symbol] = bars, action
        receipts[str(receipt.relative_to(ROOT))] = sha(receipt)
    return tables, receipts


def simulate(picks, tables, bps):
    previous, entry, exit_day = map(pd.Timestamp, ('2026-11-18', '2026-11-19', '2026-11-20'))
    rate = Decimal(bps) / 10000
    cash, positions, orders, unknown = CAPITAL, {}, [], []
    for symbol in picks:
        table, _ = tables[symbol]
        reason = opening_guard(table, entry, previous, 'buy')
        if reason:
            orders.append(dict(symbol=symbol, side='buy', qty=0, reason=reason))
            continue
        raw = number(table.at[entry, 'raw_open'])
        price = raw * (1 + rate)
        capacity = int(number(table.at[previous, 'amount']) * Decimal('.01') / raw) // 100 * 100
        qty = min(capacity, buy_quantity(entry, price, min(CAPITAL / 20, cash)))
        if not qty:
            orders.append(dict(symbol=symbol, side='buy', qty=0, reason='CASH_LOT_OR_CAPACITY'))
            continue
        fees = order_fees(entry, 'buy', qty * price)['total']
        paid = money(qty * price + fees)
        cash -= paid
        positions[symbol] = qty
        orders.append(dict(symbol=symbol, side='buy', qty=qty, price=str(price), fees=str(fees), cash_delta=str(-paid)))
    for symbol, qty in positions.items():
        table, action = tables[symbol]
        reason = opening_guard(table, exit_day, entry, 'sell')
        if action:
            reason = 'POTENTIAL_ENTITLEMENT_NEEDS_PRIMARY_TERMS'
        raw = number(table.at[exit_day, 'raw_open'])
        if not reason and qty > int(number(table.at[entry, 'amount']) * Decimal('.01') / raw):
            reason = 'EXIT_CAPACITY_UNRESOLVED'
        if reason:
            unknown.append(dict(symbol=symbol, reason=reason))
            orders.append(dict(symbol=symbol, side='sell', qty=0, reason=reason))
            continue
        price = raw * (1 - rate)
        fees = order_fees(exit_day, 'sell', qty * price)['total']
        proceeds = money(qty * price - fees)
        cash += proceeds
        orders.append(dict(symbol=symbol, side='sell', qty=qty, price=str(price), fees=str(fees), cash_delta=str(proceeds)))
    expected = CAPITAL + sum((Decimal(o['cash_delta']) for o in orders if 'cash_delta' in o), ZERO)
    assert expected == cash and cash >= 0
    return dict(slippage_bps=bps, historical_paper_net_pnl_cny=str(cash - CAPITAL) if not unknown else None,
                historical_paper_net_return=float(cash / CAPITAL - 1) if not unknown else None,
                unresolved_exits=unknown, orders=orders)


def run(protocol):
    spec, selected = load(protocol)
    tables, sources = histories(spec, selected)
    scenarios = {name: [simulate(rows, tables, bps) for bps in COSTS] for name, rows in selected.items()}
    target = ROOT / spec['report']
    write_json(target, dict(status='FROZEN_SIGNAL_SINGLE_COHORT_H1_PAPER_EXECUTION', checked_at=utcnow(),
               protocol_sha256=sha(path(protocol)), signal_date='2026-11-18', entry='2026-11-19',
               scheduled_exit='2026-11-20', sampled_symbols=len(tables), principal_cny=200000,
               source_sha256=sources, results=scenarios, actual_broker_reconciled=False,
               qualified_win_rate=None, independent_signal_cohorts=1))
    print({name: [(r['slippage_bps'], r['historical_paper_net_pnl_cny'], r['unresolved_exits']) for r in values]
           for name, values in scenarios.items()})


if __name__ == '__main__':
    action, protocol = sys.argv[1:]
    if action == 'collect':
        subprocess.run([sys.executable, __file__, 'worker', protocol], check=True, timeout=80)
    else:
        {'worker': collect_worker, 'replay': run}[action](protocol)
