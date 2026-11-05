"""Registered ASR v5 diagnostic comparison; never writes production models."""
import os
os.environ.setdefault('OMP_NUM_THREADS','1')
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')

import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from asr_factors import alpha158, asr_extra
from execution_v3 import _prepare
from model_pipeline_v3 import fit, prepare
from research_execution import simulate_batches
from run_expanded_research import block_compare_length, cohorts, temporal_folds
from run_research_iteration import digest, write_json

ROOT = Path(__file__).resolve().parent
PRED_COLS = ['date','symbol','forward_ret','label_end','benchmark_ma60']
BASE = 'asr_current66'


def checked_baseline(path, previous):
    expected = previous['all_output_sha256'][path.name]
    if digest(path) != expected:
        raise ValueError('ASR baseline prediction fingerprint mismatch')
    return pd.read_pickle(path)


def identical_candidates(p, baseline):
    if not p[['date','symbol']].reset_index(drop=True).equals(baseline[['date','symbol']].reset_index(drop=True)):
        raise ValueError('Changed test clock/candidate rows')
    if not np.allclose(p.forward_ret, baseline.forward_ret, equal_nan=True):
        raise ValueError('Changed evaluation labels')


def run(spec_file='research/asr_v5.json'):
    spec_path = ROOT/spec_file
    spec = json.loads(spec_path.read_text())
    data, source = ROOT/spec['data']['output'], ROOT/spec['data']['base']
    manifest = json.loads((source/'manifest.json').read_text())
    amounts = json.loads((data/'amount_manifest.json').read_text())
    if manifest['snapshot_fingerprint'] != spec['data']['snapshot_fingerprint'] or amounts['base_snapshot'] != manifest['snapshot_fingerprint']:
        raise ValueError('Unregistered snapshot')
    out = data/'results'
    out.mkdir(exist_ok=False)
    (out/'models').mkdir()
    publish = ROOT/'reports_v3/asr_v5'
    publish.mkdir(parents=True,exist_ok=True)
    bars = {}
    for name, sha in manifest['files'].items():
        path = source/'bars'/name
        if digest(path) != sha:
            raise ValueError('Mutated bars: '+name)
        b = pd.read_csv(path,parse_dates=['date'])
        if path.stem != 'sh000300':
            amount = data/'amount'/name
            if digest(amount) != amounts['files'][name]:
                raise ValueError('Mutated amount: '+name)
            b = b.merge(pd.read_csv(amount,parse_dates=['date']),on='date',validate='one_to_one')
        bars[path.stem] = b
    u = pd.read_csv(source/'frozen_universe.csv')
    u = u[~u.symbol.eq('sz000564')]
    if len(u) != spec['data']['stock_count']:
        raise ValueError('Changed frozen stock cohort')
    cfg = json.loads((ROOT/'config.json').read_text())
    cfg['horizon'] = spec['rolling']['horizon']
    panel, basecols, bench = prepare(u,bars,cfg)
    panel['benchmark_ma60'] = panel.date.map(bench.close/bench.close.rolling(60).mean()-1)
    panel = panel.reset_index(drop=True)
    calendar = pd.DatetimeIndex(bench.index)
    sessions = calendar[(calendar>=spec['rolling']['start'])&(calendar<=spec['rolling']['end'])]
    original = json.loads((source/'results/metadata.json').read_text())
    baseline_path = ROOT/spec['baseline']['source_predictions']
    baseline = checked_baseline(baseline_path,original)
    expected = panel[panel.date.isin(sessions)&panel.liq_ok]
    identical_candidates(expected,baseline)
    source_files = ['run_asr_research.py','asr_factors.py','enrich_asr_amount.py',
                    'model_pipeline_v3.py','feature_engine.py','research_execution.py',
                    'execution_v3.py','audit_research_run.py','run_expanded_research.py']
    summary = dict(name='asr',version='asr-v5-diagnostic',status='DIAGNOSTIC_ONLY_PIT_ST_BLOCKED',
                   registered_commit='eadb2cc',spec_sha256=digest(spec_path),
                   snapshot_fingerprint=manifest['snapshot_fingerprint'],
                   amount_manifest_sha256=digest(data/'amount_manifest.json'),
                   stocks=len(u),stock_bars=sum(len(bars[s]) for s in u.symbol),
                   baseline_source_sha256=digest(baseline_path),historical_results_already_observed=True,
                   untouched_final_test=False,live_trading_approved=False,forward_validation=False,
                   frozen_production_model_sha256=digest(ROOT/'models_v3/bundle.joblib'),
                   source_sha256={f:digest(ROOT/f) for f in source_files},
                   versions={p:__import__('importlib.metadata',fromlist=['version']).version(p)
                             for p in ['numpy','pandas','scikit-learn','lightgbm']},
                   config=cfg,trials=[],folds=[],failures=[],accuracy={},latest_models={})
    write_json(out/'metadata.json',summary)
    baseline.to_pickle(out/(BASE+'_scores.pkl'))
    # All three ASR extensions share one causal feature computation per stock.
    extra_parts = {k:[] for k in ['residual6','components6','liquidity6']}
    for s in u.symbol:
        for group, frame in asr_extra(bars[s],bars['sh000300']).items():
            frame['date'],frame['symbol'] = bars[s].date,s
            extra_parts[group].append(frame)
    groups = [('residual6',['asr_residual72']),('components6',['asr_components72']),
              ('liquidity6',['asr_liquidity72']),('alpha158',['qlib158_lgbm_adapted','qlib158_ridge_adapted'])]
    for group,names in groups:
        if group == 'alpha158':
            pieces = []
            for i,s in enumerate(u.symbol):
                frame = alpha158(bars[s])
                frame['date'],frame['symbol'] = bars[s].date,s
                pieces.append(frame)
                if i%100 == 0:
                    print('Alpha158 features',i,'/',len(u),flush=True)
            extra = pd.concat(pieces,ignore_index=True)
            del pieces
        else:
            extra = pd.concat(extra_parts.pop(group),ignore_index=True)
        newcols = [c for c in extra if c not in ['date','symbol']]
        cols = newcols if group == 'alpha158' else basecols+newcols
        keep = list(dict.fromkeys(([] if group=='alpha158' else basecols)+
                                 PRED_COLS+['target','liq_ok']))
        current = panel[keep].merge(extra,on=['date','symbol'],validate='one_to_one',sort=False)
        del extra
        parts = {name:[] for name in names}
        for a,tr,te,info in temporal_folds(current,calendar,spec['rolling']):
            for name in names:
                m,n = fit(spec['challengers'][name]['kind'],tr,cols,cfg)
                p = te[PRED_COLS].copy()
                p['score'] = m.predict(te[cols].astype('float32'))
                if not np.isfinite(p.score).all():
                    raise ValueError('Nonfinite prediction: '+name)
                p['score_pct'] = p.groupby('date').score.rank(pct=True)
                parts[name].append(p)
                target = out/'models'/f'{name}_{a.date()}.joblib'
                joblib.dump(dict(model=m,features=cols,fold=info,diagnostic_only=True,
                                 asr_version=summary['version'],config=cfg),target)
                summary['latest_models'][name] = str(target.relative_to(out))
            summary['folds'].append(dict(group=group,features=len(cols),**info))
            print('ASR rolling',group,info,flush=True)
        for name in names:
            p = pd.concat(parts[name],ignore_index=True)
            identical_candidates(p,baseline)
            p.to_pickle(out/(name+'_scores.pkl'))
        del current,parts,tr,te
        write_json(out/'metadata.json',summary)
    del panel,expected,extra_parts
    control = baseline[PRED_COLS].copy()
    control['score'] = [int(hashlib.sha256(f'20261104|{d.date()}|{s}'.encode()).hexdigest()[:13],16)/16**13
                        for d,s in zip(control.date,control.symbol)]
    control.to_pickle(out/'control_h5_scores.pkl')
    del control,baseline
    prepared = _prepare(bars,u.symbol.tolist())
    ec = dict(initial_cash=200000.,gross_exposure=1.,top_k=20,max_position_weight=.05,
              commission_rate=.0003,min_commission=5.,transfer_rate=.00001,max_participation=.01)
    names = [BASE]+list(spec['challengers'])+['control_h5']
    references = {}
    for name in names:
        p = pd.read_pickle(out/(name+'_scores.pkl'))
        valid = p.forward_ret.notna()
        ic = p[valid].groupby('date').apply(lambda g:g.score.corr(g.forward_ret,method='spearman'),include_groups=False).dropna()
        summary['accuracy'][name] = dict(scored_rows=len(p),label_coverage=float(valid.mean()),
                                         ic_dates=len(ic),mean_rank_ic=float(ic.mean()))
        for year in [None]+list(range(2013,2027)):
            clock = sessions if year is None else sessions[sessions.year==year]
            q = p[p.date.isin(clock)]
            for bps in spec['execution']['slippage_bps_each_side'] if year is None else [5]:
                key = f'{name}__{bps}bps' if year is None else f'{name}__{year}'
                metrics,e,o,t = simulate_batches(q[['date','symbol','score']],prepared,clock,5,
                                                  ec|dict(slippage_bps=bps),mode='diagnostic')
                for suffix,df in [('equity',e),('orders',o),('batches',t)]:
                    df.to_csv(out/f'{key}__{suffix}.csv',index=False)
                trial = dict(id=key,name=name,year=year,slippage_bps=bps,metrics=metrics)
                if year is None:
                    trial['cohorts'] = cohorts(t,p)
                if name == BASE:
                    references[(year,bps)] = t
                else:
                    trial['vs_current_asr'] = block_compare_length(t,references[(year,bps)],clock,20)
                summary['trials'].append(trial)
                print('ASR account',key,{k:metrics[k] for k in ['closed_batches','win_rate','mean_net_return','cumulative_return','max_drawdown']},flush=True)
        write_json(out/'metadata.json',summary)
    if len(summary['trials']) != spec['evaluation']['expected_total_account_runs']:
        raise ValueError('Missing registered account runs')
    if digest(ROOT/'models_v3/bundle.joblib') != summary['frozen_production_model_sha256']:
        raise ValueError('Production model changed')
    summary['all_output_sha256'] = {str(p.relative_to(out)):digest(p) for p in sorted(out.rglob('*'))
                                     if p.is_file() and p.name!='metadata.json'}
    write_json(out/'metadata.json',summary)
    write_json(publish/'summary.json',summary)
    write_json(publish/'amount_audit.json',amounts)
    print('ASR COMPLETE',len(summary['trials']),'accounts',flush=True)


if __name__ == '__main__':
    run()
