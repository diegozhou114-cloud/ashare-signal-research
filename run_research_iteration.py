"""Reproduce preregistered isolated comparisons; no frozen models/reports overwritten.

Usage: .venv/bin/python run_research_iteration.py
Raw data, models, predictions and receipts stay in ignored data_research/.
The selected run spec names the directory for compact audit/results.
"""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')

import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from execution_v3 import _prepare
from model_pipeline_v3 import fit, prepare, walk
from research_execution import simulate_batches

ROOT = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))


def rule_scores(panel, bars):
    p = panel[['date', 'symbol', 'liq_ok', 'ret_5', 'ret_20', 'ret_60', 'ret_3', 'ma_60']].copy()
    rank = lambda s: p.groupby('date')[s].rank(pct=True)
    out = { 'strength': (rank('ret_5')+rank('ret_20'))/2,
            'pullback': (rank('ret_60')-rank('ret_3')).where((p.ret_60 > 0)&(p.ma_60 > 0)&(p.ret_3 < 0)) }
    extra = []
    for s, b in bars.items():
        if s == 'sh000300':
            continue
        prevhigh = b.high.rolling(20).max().shift(1)
        prevvol = b.volume.rolling(20).mean().shift(1)
        extra.append(pd.DataFrame(dict(date=b.date, symbol=s,
                                      break_excess=b.close/prevhigh-1,
                                      break_volume=b.volume/prevvol)))
    x = p[['date', 'symbol']].merge(pd.concat(extra), on=['date', 'symbol'], how='left', validate='one_to_one')
    score = x.groupby('date').break_excess.rank(pct=True)+x.groupby('date').break_volume.rank(pct=True)
    out['breakout'] = score.where((x.break_excess > 0)&(x.break_volume > 1)).to_numpy()
    out['control'] = np.array([int(hashlib.sha256(f'20261104|{d.date()}|{s}'.encode()).hexdigest()[:13], 16)/16**13
                               for d, s in zip(p.date, p.symbol)])
    for k, v in out.items():
        p[k] = v
    return p


def block_comparison(trades, baseline, sessions, seed=20261104, repeats=1000):
    """Paired calendar bootstrap, preserving all same-date trades and overlaps."""
    def daily(t):
        if t.empty:
            return np.zeros((len(sessions), 3))
        a = t[t.closed].copy()
        a['win'] = (a.net_return > 0).astype(int)
        return a.groupby('entry_date').agg(n=('win', 'size'), w=('win', 'sum'), r=('net_return', 'sum')).reindex(sessions, fill_value=0).to_numpy()
    a, b = daily(trades), daily(baseline)
    rng = np.random.default_rng(seed)
    vals = []
    n = len(sessions)
    for _ in range(repeats):
        starts = rng.integers(0, max(1, n-19), size=int(np.ceil(n/20)))
        idx = np.concatenate([np.arange(s, min(s+20, n)) for s in starts])[:n]
        x, y = a[idx].sum(axis=0), b[idx].sum(axis=0)
        if x[0] == 0:
            continue
        vals.append([x[1]/x[0], x[2]/x[0],
                     x[1]/x[0]-y[1]/y[0] if y[0] else np.nan,
                     x[2]/x[0]-y[2]/y[0] if y[0] else np.nan])
    if not vals:
        return dict(successful_replicates=0)
    a = np.asarray(vals)
    result = dict(successful_replicates=len(a), block_sessions=20)
    for i, k in enumerate(['win_rate', 'mean_net_return', 'win_rate_delta', 'mean_net_return_delta']):
        v = a[:, i]; v = v[np.isfinite(v)]
        result[k+'_95pct'] = np.quantile(v, [.025, .975]).tolist() if len(v) else None
    return result


def main(spec_path=None):
    spec_path = ROOT/(spec_path or 'research/run_spec_v2_100pct.json')
    spec = json.loads(spec_path.read_text())
    work = ROOT/spec['snapshot']
    results = work/spec.get('results_directory', 'results')
    results.mkdir(exist_ok=False)
    publish = ROOT/spec.get('publish_directory', 'reports_v3/iteration_v1')
    publish.mkdir(parents=True, exist_ok=True)
    audit = json.loads((work/'data_audit.json').read_text())
    if audit['bad']:
        raise RuntimeError('Data audit failed')
    # Read only the immutable copies and verify bytes before fitting.
    bars = {}
    for rec in audit['records']:
        path = work/'bars'/(rec['symbol']+'.csv')
        if digest(path) != rec['snapshot_sha256']:
            raise RuntimeError('Snapshot mutated: '+str(path))
        bars[rec['symbol']] = pd.read_csv(path, parse_dates=['date'])
    u = pd.read_csv(work/'frozen_universe.csv')
    u = u[~u.symbol.isin(audit['excluded_prior_quality'])]
    cfg = json.loads((ROOT/'config.json').read_text())
    cal = pd.DatetimeIndex(bars['sh000300'].date)
    metadata = dict(spec_sha256=digest(spec_path), snapshot_fingerprint=audit['snapshot_fingerprint'],
                    source_sha256={p: digest(ROOT/p) for p in ['run_research_iteration.py', 'research_execution.py', 'execution_v3.py', 'model_pipeline_v3.py', 'feature_engine.py']},
                    frozen_model_sha256=digest(ROOT/'models_v3/bundle.joblib'),
                    data_audit={k:v for k,v in audit.items() if k!='records'}, trials=[],
                    status='DIAGNOSTIC_ONLY_PIT_ST_BLOCKED', live_trading_approved=False,
                    forward_validation=False, probability_filter_fitted=False)
    write_json(results/'metadata.json', metadata)
    predictions, panels = {}, {}
    for h in spec['horizons']:
        cfg['horizon'] = h
        panel, fc, _ = prepare(u, bars, cfg, exclude=set())
        panel = panel.reset_index(drop=True)
        first = cal[cal >= '2024-01-01'][0]
        train_end = cal[cal.get_loc(first)-spec['gap_sessions']]
        tr = panel[(panel.date >= '2021-01-01')&(panel.date < train_end)&(panel.label_end < first)]
        assert tr.label_end.max() < first
        test = panel[(panel.date >= first)&panel.liq_ok].copy()
        m, n = fit('linear', tr, fc, cfg)
        joblib.dump(dict(model=m, features=fc, trained_before=str(train_end), training_rows=n), results/f'ridge_h{h}.joblib')
        test['ridge'] = m.predict(test[fc].astype('float32'))
        rules = rule_scores(panel, bars).set_index(['date', 'symbol'])
        test = test.join(rules[['strength','pullback','breakout','control']], on=['date', 'symbol'])
        if h == 5:
            lm, _ = fit('lightgbm', tr, fc, cfg)
            joblib.dump(dict(model=lm, features=fc, trained_before=str(train_end)), results/'lightgbm_h5.joblib')
            test['lightgbm'] = lm.predict(test[fc].astype('float32'))
            panels['h5'] = panel
        families = spec['base_families']+['control']+(['lightgbm'] if h == 5 else [])
        for family in families:
            name = f'{family}_h{h}'
            predictions[name] = test[['date', 'symbol', family]].rename(columns={family:'score'})
            predictions[name].to_pickle(results/(name+'_scores.pkl'))
        print(f'Trained h={h}, rows={n}, features={len(fc)}, last_label={tr.label_end.max()}', flush=True)
    # Corrected original rolling algorithm is a separate reference, not a contestant
    # trained with the static pre-2024 split.
    cfg['horizon'] = 5
    rolling, folds = walk(panels.pop('h5'), fc, cfg)
    for col in ['lightgbm', 'linear']:
        predictions['rolling_'+col+'_h5'] = rolling[['date','symbol',col]].rename(columns={col:'score'})
    # Rolling references begin later than 2025-01: their control must use the
    # exact same prediction clock/rebalance phase, including the initial cash days.
    control = predictions['control_h5']
    predictions['rolling_control_h5'] = control[control.date.isin(rolling.date.unique())]
    metadata['corrected_rolling_folds'] = folds
    execbars = _prepare(bars, sorted(set(u.symbol)))
    ledgers = {}
    for period, (start, end) in spec['periods'].items():
        sessions = cal[(cal >= start)&(cal <= end)]
        for name, pred in predictions.items():
            h = int(name[-1])
            if name.startswith('rolling_') and period != 'observed_replay':
                continue
            lo = sessions[spec['gap_sessions']]
            p = pred[(pred.date >= lo)&(pred.date <= sessions[-1])]
            if p.empty:
                continue
            key = period+'__'+name
            m,e,o,t = simulate_batches(p, execbars, sessions, h, spec['base_execution'], mode='diagnostic')
            for suffix, frame in [('equity',e),('orders',o),('batches',t)]:
                frame.to_csv(results/(key+'__'+suffix+'.csv'), index=False)
            ledgers[key] = (m,t)
            metadata['trials'].append(dict(id=key, family=name, period=period, status='completed', metrics=m))
            print(key, json.dumps({k:m[k] for k in ['win_rate','mean_net_return','cumulative_return','max_drawdown','closed_batches','overdue_batches']}), flush=True)
    # Strict replay explicitly fails closed with unknown ST/PIT; no 0-trade win rate.
    p = predictions['ridge_h5']; sessions = cal[(cal >= '2025-01-01')]
    strict = simulate_batches(p[p.date.isin(sessions)], execbars, sessions, 5, spec['base_execution'], mode='strict')
    metadata['strict_mode'] = strict[0]
    comparisons = []
    for trial in metadata['trials']:
        key, family, period = trial['id'], trial['family'], trial['period']
        baseline = period+'__'+('rolling_control_h5' if family.startswith('rolling_') else 'control_h'+family[-1])
        sessions = cal[(cal >= spec['periods'][period][0])&(cal <= spec['periods'][period][1])]
        ci = block_comparison(ledgers[key][1], ledgers[baseline][1], sessions)
        trial['vs_same_k_control'] = ci
        if family.endswith('_h5') and not family.startswith('rolling_'):
            trial['vs_static_lightgbm_h5'] = block_comparison(ledgers[key][1], ledgers[period+'__lightgbm_h5'][1], sessions)
        if period == 'selection_validation' and family.rsplit('_h',1)[0] in spec['base_families']:
            m = trial['metrics']
            if m['entry_dates'] >= 30 and m['closed_batches'] >= 100 and ci.get('mean_net_return_95pct',[-1])[0] > 0:
                comparisons.append(trial)
    winner = max(comparisons, key=lambda x:x['metrics']['mean_net_return'])['family'] if comparisons else None
    metadata['diagnostic_screen_candidate'] = winner
    # No use of replay outcomes to pick sensitivity subjects.
    subjects = sorted(set(['ridge_h5','lightgbm_h5']+([winner] if winner else [])))
    sensitivity = []
    sessions = cal[(cal >= '2025-01-01')]
    for name in subjects:
        pred = predictions[name]
        p = pred[(pred.date >= sessions[spec['gap_sessions']])&pred.date.isin(sessions)]
        for capital in spec['sensitivity']['capital_cny']:
            for bps in spec['sensitivity']['slippage_bps']:
                config = spec['base_execution'] | dict(initial_cash=capital, slippage_bps=bps)
                m,e,o,t = simulate_batches(p, execbars, sessions, int(name[-1]), config, mode='diagnostic')
                key = f'sensitivity__{name}__{capital}__{bps}'
                for suffix, frame in [('equity',e),('orders',o),('batches',t)]:
                    frame.to_csv(results/(key+'__'+suffix+'.csv'),index=False)
                sensitivity.append(dict(family=name, capital_cny=capital, slippage_bps=bps, metrics=m))
        print('Sensitivity complete', name, flush=True)
    metadata['sensitivity'] = sensitivity
    # Theoretical same-exposure index baseline; no ETF execution claim.
    metadata['theoretical_index_cash'] = {}
    bench = bars['sh000300'].set_index('date')
    for period,(start,end) in spec['periods'].items():
        b=bench.loc[start:end]; gross=spec['base_execution']['gross_exposure']; nav=1-gross+gross*b.close/b.open.iloc[0]
        metadata['theoretical_index_cash'][period] = dict(cumulative_return=float(nav.iloc[-1]-1), max_drawdown=float((nav/np.maximum.accumulate(np.r_[1.,nav])[1:]-1).min()), costs_included=False)
    metadata['all_output_sha256'] = {p.name:digest(p) for p in sorted(results.iterdir()) if p.name!='metadata.json'}
    write_json(results/'metadata.json',metadata)
    write_json(publish/'summary.json',metadata)
    write_json(publish/'data_manifest.json',audit)
    print('Finished', winner, 'frozen model unchanged:', digest(ROOT/'models_v3/bundle.joblib') == metadata['frozen_model_sha256'], flush=True)


if __name__ == '__main__':
    import sys
    main(sys.argv[1] if len(sys.argv)>1 else None)
