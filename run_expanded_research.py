"""Expanded temporal/universe/feature/cost experiments, all diagnostic only."""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
os.environ.setdefault('OMP_NUM_THREADS','1')

import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from execution_v3 import _prepare
from model_pipeline_v3 import fit, prepare
from research_execution import simulate_batches
from run_research_iteration import block_comparison, digest, write_json

ROOT=Path(__file__).resolve().parent
META=['score_pct','ret_3','ret_20','vol_20','ma_60','benchmark_ma60','benchmark_vol20']


def temporal_folds(panel, calendar, spec):
    """Six signal-session purge plus exact label maturity; never purge test labels."""
    starts=pd.date_range(spec['start'],spec['end'],freq='2QS-JAN')
    for a,b in zip(starts, list(starts[1:])+[pd.Timestamp(spec['end'])+pd.Timedelta(days=1)]):
        sessions=calendar[(calendar>=a)&(calendar<b)]
        if len(sessions)==0: continue
        i=calendar.get_loc(sessions[0]); cutoff=calendar[i-spec['gap_sessions']]
        tr=panel[(panel.date<cutoff)&(panel.label_end<sessions[0])]
        dates=sorted(tr.date.unique())[-spec['training_sessions']:]
        tr=tr[tr.date.isin(dates)&tr.liq_ok&tr.target.notna()]
        if tr.date.nunique()<spec['minimum_eligible_train_dates']:
            raise ValueError('Insufficient train dates at '+str(a))
        te=panel[panel.date.isin(sessions)&panel.liq_ok].copy()
        assert tr.label_end.max()<sessions[0]
        yield a,tr,te,dict(test_start=str(sessions[0].date()),test_end=str(sessions[-1].date()),
                          train_start=str(tr.date.min().date()),train_end=str(tr.date.max().date()),
                          last_train_label=str(tr.label_end.max().date()),train_rows=len(tr),
                          train_dates=tr.date.nunique(),test_rows=len(te))


def closed_training_rows(trades, features, start, end, next_start, calendar, gap=6):
    boundary=calendar[calendar.get_loc(calendar[calendar>=next_start][0])-gap]
    t=trades[trades.closed&(trades.entry_date>=start)&(trades.entry_date<=end)&
             (trades.entry_date<boundary)&(trades.exit_date<next_start)].copy()
    x=t.merge(features[['date','symbol']+META],left_on=['signal_date','symbol'],
              right_on=['date','symbol'],how='left',validate='many_to_one')
    if len(x)<100 or x.pnl.gt(0).nunique()<2:
        raise ValueError('Insufficient matured positive/negative net batches')
    return x


def probability_filter(pred, trades, calendar):
    """OOF base predictions -> actual net labels -> separate-time Platt fit."""
    train=closed_training_rows(trades,pred,'2023-07-01','2024-06-30',pd.Timestamp('2024-07-01'),calendar)
    cal=closed_training_rows(trades,pred,'2024-07-01','2024-12-31',pd.Timestamp('2025-01-01'),calendar)
    m=make_pipeline(SimpleImputer(strategy='median'),StandardScaler(),
                    LogisticRegression(C=1.,max_iter=1000,random_state=20261104))
    m.fit(train[META],train.pnl.gt(0))
    raw=m.predict_proba(cal[META])[:,1].clip(1e-6,1-1e-6)
    platt=LogisticRegression(C=1.,random_state=20261104)
    platt.fit(np.log(raw/(1-raw)).reshape(-1,1),cal.pnl.gt(0))
    p=pred[pred.date>='2025-01-01'].copy()
    raw=m.predict_proba(p[META])[:,1].clip(1e-6,1-1e-6)
    p['profit_probability']=platt.predict_proba(np.log(raw/(1-raw)).reshape(-1,1))[:,1]
    w=float(train.loc[train.net_return>0,'net_return'].mean())
    loss=float(train.loc[train.net_return<=0,'net_return'].mean())
    p['expected_net_return']=p.profit_probability*w+(1-p.profit_probability)*loss
    # Retain every date/symbol, putting rejected scores at NaN preserves entry clock.
    p['score']=p.score.where(p.expected_net_return>0)
    info=dict(train_batches=len(train),calibration_batches=len(cal),train_last_exit=str(train.exit_date.max().date()),
              calibration_last_exit=str(cal.exit_date.max().date()),mean_win=w,mean_nonwin=loss,
              candidate_coverage=float(p.score.notna().mean()),qualified_profit_probability_model=False)
    return p,dict(classifier=m,calibrator=platt,features=META,info=info),info


def cohorts(trades,pred):
    if not len(trades):return []
    x=trades.merge(pred[['date','symbol','benchmark_ma60']],left_on=['signal_date','symbol'],right_on=['date','symbol'],validate='many_to_one')
    x['half_year']=x.entry_date.dt.year.astype(str)+'H'+np.where(x.entry_date.dt.month<=6,'1','2')
    x['year']=x.entry_date.dt.year.astype(str)
    x['market_trend']=np.where(x.benchmark_ma60>0,'above_MA60','below_MA60')
    out=[]
    for field in ['year','half_year','market_trend']:
        for key,g in x.groupby(field):
            c=g[g.closed]
            out.append(dict(field=field,cohort=str(key),batches=len(g),closed=len(c),
                            win_rate=float(c.net_return.gt(0).mean()) if len(c) else None,
                            mean_net_return=float(c.net_return.mean()) if len(c) else None,
                            entry_dates=g.entry_date.nunique(),unclosed=int((~g.closed).sum())))
    return out


def probability_metrics(pred,trades):
    done=trades[trades.closed]
    x=done.merge(pred[['date','symbol','profit_probability']],left_on=['signal_date','symbol'],right_on=['date','symbol'],validate='many_to_one')
    if not len(x):return dict(closed_batches=0)
    y=x.net_return.gt(0).astype(int); p=x.profit_probability
    bins=[]
    for lo in np.arange(0,1,.1):
        q=x[(p>=lo)&(p<lo+.1)]
        if len(q):bins.append(dict(lower=float(lo),upper=float(lo+.1),n=len(q),
                                   predicted=float(q.profit_probability.mean()),observed=float(q.net_return.gt(0).mean())))
    return dict(closed_batches=len(x),brier=float(brier_score_loss(y,p)),
                log_loss=float(log_loss(y,p,labels=[0,1])),bins=bins,
                note='Selected executed diagnostic batches; not qualification of population or future calibration')


def run(spec_file='research/time_extension_v4.json'):
    spec_path=ROOT/spec_file;spec=json.loads(spec_path.read_text())
    data=ROOT/spec['data']['expanded_snapshot'];manifest=json.loads((data/'manifest.json').read_text())
    out=data/'results';out.mkdir(exist_ok=False);(out/'models').mkdir()
    publish=ROOT/'reports_v3'/spec_path.stem;publish.mkdir(parents=True,exist_ok=True)
    bars={}
    for name,sha in manifest['files'].items():
        path=data/'bars'/name
        if digest(path)!=sha: raise ValueError('Mutated bars '+name)
        bars[path.stem]=pd.read_csv(path,parse_dates=['date'])
    u=pd.read_csv(data/'frozen_universe.csv');u=u[~u.symbol.eq('sz000564')]
    cal=pd.DatetimeIndex(bars['sh000300'].date)
    cfg=json.loads((ROOT/'config.json').read_text());predictions={};folds=[]
    summary=dict(version=spec_path.stem,status='DIAGNOSTIC_ONLY_PIT_ST_BLOCKED',
                 spec_sha256=digest(spec_path),snapshot_fingerprint=manifest['snapshot_fingerprint'],
                 stocks=len(u),bars=sum(len(b) for b in bars.values()),new_stocks=0 if manifest.get('original_cohort_only') else manifest['successful'],
                 failed_new_symbols=manifest['failed'],capital_assumption_cny=200000,gross_exposure=1.,
                 source_sha256={f:digest(ROOT/f) for f in ['run_expanded_research.py','research_execution.py','model_pipeline_v3.py','feature_engine.py','execution_v3.py','audit_research_run.py']},
                 frozen_production_model_sha256=digest(ROOT/'models_v3/bundle.joblib'),
                 trials=[],folds=folds,failures=[],live_trading_approved=False,forward_validation=False,
                 config=cfg,versions={p:__import__('importlib.metadata',fromlist=['version']).version(p) for p in ['pandas','numpy','scikit-learn','lightgbm']})
    write_json(out/'metadata.json',summary)
    for h in spec['rolling']['horizons']:
        cfg['horizon']=h; panel,fc,bench=prepare(u,bars,cfg)
        panel['benchmark_ma60']=panel.date.map(bench.close/bench.close.rolling(60).mean()-1)
        panel['benchmark_vol20']=panel.date.map(bench.close.pct_change(fill_method=None).rolling(20).std())
        parts={f'{kind}_{group}_h{h}':[] for kind in spec['rolling']['models'] for group in spec['rolling']['feature_sets']
               if 'variants' not in spec['rolling'] or f'{kind}_{group}_h{h}' in spec['rolling']['variants']}
        for a,tr,te,info in temporal_folds(panel,cal,spec['rolling']):
            for group,cols in spec['rolling']['feature_sets'].items():
                cols=fc if group=='full66' else cols
                for kind in spec['rolling']['models']:
                    name=f'{kind}_{group}_h{h}'
                    if name not in parts:continue
                    m,n=fit(kind,tr,cols,cfg)
                    p=te[['date','symbol','forward_ret','label_end','ret_3','ret_20','vol_20','ma_60','benchmark_ma60','benchmark_vol20']].copy()
                    p['score']=m.predict(te[cols].astype('float32'))
                    p['score_pct']=p.groupby('date').score.rank(pct=True)
                    parts[name].append(p)
                    joblib.dump(dict(model=m,features=cols,fold=info,diagnostic_only=True),out/'models'/f'{name}_{a.date()}.joblib')
            folds.append(dict(horizon=h,**info));print('Expanded rolling',h,info,flush=True)
        for name,pieces in parts.items():
            predictions[name]=pd.concat(pieces,ignore_index=True)
            predictions[name].to_pickle(out/(name+'_scores.pkl'))
        c=predictions[f'linear_full66_h{h}'].copy()
        c['score']=[int(hashlib.sha256(f"20261104|{d.date()}|{s}".encode()).hexdigest()[:13],16)/16**13 for d,s in zip(c.date,c.symbol)]
        predictions[f'control_h{h}']=c
        del panel
    prepared=_prepare(bars,u.symbol.tolist());sessions=cal[(cal>=spec['rolling']['start'])&(cal<=spec['rolling']['end'])]
    ec=dict(initial_cash=200000.,gross_exposure=1.,top_k=20,max_position_weight=.05,
            commission_rate=.0003,min_commission=5.,transfer_rate=.00001,max_participation=.01)
    outputs={};accuracy={}

    def execute(name,p,h,bps,extra=None):
        key=f'{name}__{bps}bps';m,e,o,t=simulate_batches(p[['date','symbol','score']],prepared,
                    sessions[sessions>='2025-01-01'] if name.startswith(('meta_','evaluation_')) else sessions,h,ec|dict(slippage_bps=bps)|(extra or {}),mode='diagnostic')
        for suffix,df in [('equity',e),('orders',o),('batches',t)]:df.to_csv(out/f'{key}__{suffix}.csv',index=False)
        trial=dict(id=key,name=name,slippage_bps=bps,metrics=m,cohorts=cohorts(t,p))
        summary['trials'].append(trial);outputs[key]=(trial,t)
        print('Expanded backtest',key,{k:m[k] for k in ['win_rate','mean_net_return','cumulative_return','max_drawdown']},flush=True)
        return trial,t

    for name,p in predictions.items():
        valid=p.forward_ret.notna();ic=p[valid].groupby('date').apply(lambda g:g.score.corr(g.forward_ret,method='spearman'),include_groups=False).dropna()
        accuracy[name]=dict(label_coverage=float(valid.mean()),scored_rows=len(p),ic_dates=len(ic),mean_rank_ic=float(ic.mean()))
        h=int(name[-1])
        for bps in spec['execution']['slippage_bps']:
            execute(name,p,h,bps)
            if '_full66_' in name:
                execute(name+'_k10',p,h,bps,dict(top_k=10,max_position_weight=.1))
    # Meta comparisons reset both accounts on exactly the same evaluation clock.
    meta_names=spec['diagnostic_meta_filter']['base_models'] if spec['diagnostic_meta_filter'].get('enabled',True) else []
    for name in meta_names+(['control_h5'] if meta_names else []):
        p=predictions[name];p=p[p.date>='2025-01-01']
        for bps in spec['execution']['slippage_bps']:
            execute('evaluation_'+name,p,5,bps)
    # Out-of-fit meta labels are observed actual batches, not theoretical target signs.
    for name in meta_names:
        try:
            p,bundle,info=probability_filter(predictions[name],outputs[name+'__5bps'][1],cal)
            joblib.dump(bundle,out/'models'/('meta_'+name+'.joblib'))
            for bps in spec['execution']['slippage_bps']:
                trial,t=execute('meta_'+name,p,5,bps)
                trial['meta_training']=info;trial['probability_metrics']=probability_metrics(p,t)
        except ValueError as e:
            summary['failures'].append(dict(experiment='meta_'+name,error=str(e)))
    for trial,t in outputs.values():
        if trial['slippage_bps']!=5:continue
        name=trial['name'];h=trial['metrics']['horizon']
        prefix='evaluation_' if name.startswith(('meta_','evaluation_')) else ''
        compare_sessions=sessions[sessions>='2025-01-01'] if prefix else sessions
        baseline=prefix+f'linear_full66_h{h}__5bps'
        ref=outputs[baseline][1]
        trial['vs_full66_ridge']=block_comparison(t,ref,compare_sessions)
        trial['vs_control']=block_comparison(t,outputs[prefix+f'control_h{h}__5bps'][1],compare_sessions)
        if '_h5' in name:
            for length in [10,40]:
                trial[f'vs_ridge_block_{length}']=block_compare_length(t,ref,compare_sessions,length)
    summary['accuracy']=accuracy
    summary['all_output_sha256']={str(p.relative_to(out)):digest(p) for p in sorted(out.rglob('*')) if p.is_file() and p.name!='metadata.json'}
    write_json(out/'metadata.json',summary);write_json(publish/'summary.json',summary)
    write_json(publish/'data_manifest.json',manifest)
    print('EXPANDED COMPLETE',len(summary['trials']),'accounts, failures',summary['failures'],flush=True)


def block_compare_length(trades,baseline,sessions,length):
    """Same paired calendar statistics; alternative preregistered block lengths."""
    def daily(t):
        c=t[t.closed].copy();c['win']=c.net_return.gt(0).astype(int)
        return c.groupby('entry_date').agg(n=('win','size'),w=('win','sum'),r=('net_return','sum')).reindex(sessions,fill_value=0).to_numpy()
    a,b=daily(trades),daily(baseline);rng=np.random.default_rng(20261104);v=[];n=len(sessions)
    for _ in range(1000):
        starts=rng.integers(0,n-length+1,int(np.ceil(n/length)));idx=np.concatenate([np.arange(s,s+length) for s in starts])[:n]
        x,y=a[idx].sum(axis=0),b[idx].sum(axis=0)
        if x[0] and y[0]:v.append([x[1]/x[0]-y[1]/y[0],x[2]/x[0]-y[2]/y[0]])
    return dict(block_sessions=length,win_rate_delta_95pct=np.quantile(v,[.025,.975],axis=0)[:,0].tolist(),
                mean_net_return_delta_95pct=np.quantile(v,[.025,.975],axis=0)[:,1].tolist()) if v else dict(successful_replicates=0)


if __name__=='__main__':
    import sys
    run(sys.argv[1] if len(sys.argv)>1 else 'research/time_extension_v4.json')
