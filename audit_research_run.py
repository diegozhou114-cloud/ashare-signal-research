"""Independently reconcile persisted research receipts, batches and NAV."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd


def audit(path):
    path = Path(path)
    meta = json.loads((path/'metadata.json').read_text())
    for name, expected in meta['all_output_sha256'].items():
        assert hashlib.sha256((path/name).read_bytes()).hexdigest() == expected, name
    checked, max_error, durations = 0, 0., {}
    for f in sorted(path.glob('*__equity.csv')):
        stem = f.name.removesuffix('__equity.csv')
        e = pd.read_csv(f, parse_dates=['date'])
        o = pd.read_csv(path/(stem+'__orders.csv'), parse_dates=['date'])
        t = pd.read_csv(path/(stem+'__batches.csv'), parse_dates=['entry_date','signal_date','due_date','exit_date'])
        closed = t[t.closed] if len(t) else t
        opened = t[~t.closed] if len(t) else t
        initial = float(stem.split('__')[-2]) if stem.startswith('sensitivity__') else 200000.
        fees = sum(o[c].fillna(0).sum() for c in ['commission','transfer_fee','stamp_tax'])
        buy = o.loc[o.side == 'buy','notional'].fillna(0).sum()
        sell = o.loc[o.side == 'sell','notional'].fillna(0).sum()
        cash_error = abs(float(e.cash.iloc[-1])-(initial-buy+sell-fees))
        cost_by_order = sum(o[c].fillna(0) for c in ['commission','transfer_fee','stamp_tax'])
        signed = o.notional.fillna(0)*np.where(o.side=='buy',-1.,1.)-cost_by_order
        cash_path = initial+signed.groupby(o.date).sum().reindex(e.date,fill_value=0).cumsum().to_numpy()
        assert np.allclose(cash_path,e.cash,rtol=0,atol=.011), stem+' daily cash'
        marked = opened.marked_pnl.sum() if len(opened) else 0.
        nav_error = abs(float(e.equity.iloc[-1])-initial-closed.pnl.sum()-marked)
        max_error = max(max_error, cash_error, nav_error)
        assert cash_error < .011 and nav_error < .011, (stem,cash_error,nav_error)
        assert (e.cash >= 0).all()
        assert (closed.exit_date > closed.entry_date).all()
        assert (closed.exit_date >= closed.due_date).all()
        assert t.batch_id.is_unique
        filled = o[o.filled_qty > 0]
        purchases = filled[filled.side == 'buy']
        assert np.allclose(purchases.filled_qty % 100, 0.)
        nav = np.r_[1., e.nav.to_numpy()]
        underwater = nav < np.maximum.accumulate(nav)-1e-12
        longest = current = 0
        for down in underwater:
            current = current+1 if down else 0
            longest = max(longest,current)
        durations[stem] = longest
        by_batch={key:g for key,g in filled.groupby('batch_id')}
        for b in t.itertuples():
            orders = by_batch[b.batch_id]
            buys = orders[orders.side == 'buy']
            exits = orders[orders.side == 'sell']
            assert len(buys) == 1 and buys.date.iloc[0] == b.entry_date
            assert (exits.date > b.entry_date).all()
            cost = float(buys.notional.sum()+buys.commission.sum()+buys.transfer_fee.sum())
            proceeds = sum(exits.notional)-sum(exits[c].sum() for c in ['commission','transfer_fee','stamp_tax'])
            assert abs(cost-b.entry_cost) < .011
            assert abs(proceeds-b.exit_proceeds) < .011
        checked += 1
    result = dict(status='PASS', account_runs_checked=checked,
                  max_cash_nav_reconciliation_error_cny=max_error,
                  output_hashes_verified=len(meta['all_output_sha256']),
                  auditor_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                  maximum_drawdown_duration_sessions_by_run=durations,
                  checks=['cash vs order notional/taxes/fees', 'NAV vs closed and open batch PnL',
                          'daily cash receipts',
                          'no cash overdraft', 'round lot purchases', 'T+1 exits',
                          'fixed maturity not extended', 'one entry cost per batch', 'output fingerprints'])
    (path/'ledger_audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    return result


if __name__ == '__main__':
    import sys
    print(json.dumps(audit(sys.argv[1]),ensure_ascii=False))
