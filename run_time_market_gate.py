"""One preregistered market-state gate, with identical gated control and clocks."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from execution_v3 import _prepare
from research_execution import simulate_batches
from run_expanded_research import cohorts
from run_research_iteration import block_comparison,digest,write_json

ROOT=Path(__file__).resolve().parent


def market_gate(pred):
    p=pred.copy()
    p['score']=p.score.where(p.benchmark_ma60>0)
    return p


def run():
    spec_path=ROOT/'research/time_market_gate_v4.json';spec=json.loads(spec_path.read_text())
    data=ROOT/'data_research/time_extension_v4';manifest=json.loads((data/'manifest.json').read_text())
    out=data/'market_gate_results';out.mkdir(exist_ok=False)
    bars={}
    for name,sha in manifest['files'].items():
        path=data/'bars'/name
        if digest(path)!=sha:raise ValueError('Mutated history '+name)
        bars[path.stem]=pd.read_csv(path,parse_dates=['date'])
    u=pd.read_csv(data/'frozen_universe.csv');prepared=_prepare(bars,u.symbol.tolist())
    cal=pd.DatetimeIndex(bars['sh000300'].date);cal=cal[cal>='2013-01-01']
    summary=dict(status='DIAGNOSTIC_ONLY_PIT_ST_BLOCKED',spec_sha256=digest(spec_path),
                 snapshot_fingerprint=manifest['snapshot_fingerprint'],gross_exposure_cap=1.,allow_cash=True,
                 source_sha256={f:digest(ROOT/f) for f in ['run_time_market_gate.py','research_execution.py','execution_v3.py','audit_research_run.py']},trials=[])
    for name in spec['models']:
        source='linear_full66_h5' if name=='control_h5' else name
        path=data/'results'/(source+'_scores.pkl');p=pd.read_pickle(path)
        if name=='control_h5':
            p['score']=[int(hashlib.sha256(f'20261104|{d.date()}|{s}'.encode()).hexdigest()[:13],16)/16**13 for d,s in zip(p.date,p.symbol)]
        p=market_gate(p);h=int(name[-1]);common=dict(initial_cash=200000.,gross_exposure=1.,top_k=20,max_position_weight=.05)
        for bps in spec['slippage_bps_each_side']:
            m,e,o,t=simulate_batches(p[['date','symbol','score']],prepared,cal,h,common|dict(slippage_bps=bps),mode='diagnostic')
            key=f'gate_{name}__{bps}bps'
            for suffix,df in [('equity',e),('orders',o),('batches',t)]:df.to_csv(out/(key+'__'+suffix+'.csv'),index=False)
            trial=dict(id=key,name=name,slippage_bps=bps,metrics=m,cohorts=cohorts(t,p))
            if bps==5:
                base=pd.read_csv(data/'results'/(name+'__5bps__batches.csv'),parse_dates=['entry_date'])
                trial['vs_ungated_same_model']=block_comparison(t,base,cal)
                trial['signal_date_coverage']=float(p.groupby('date').score.apply(lambda s:s.notna().any()).mean())
            summary['trials'].append(trial)
        for year in spec['annual_reset_years']:
            sessions=cal[cal.year==year];q=p[p.date.isin(sessions)]
            m,e,o,t=simulate_batches(q[['date','symbol','score']],prepared,sessions,h,common|dict(slippage_bps=5),mode='diagnostic')
            key=f'gate_{name}__{year}'
            for suffix,df in [('equity',e),('orders',o),('batches',t)]:df.to_csv(out/(key+'__'+suffix+'.csv'),index=False)
            summary['trials'].append(dict(id=key,name=name,year=year,metrics=m))
        print('Market gate complete',name,flush=True)
    summary['all_output_sha256']={p.name:digest(p) for p in sorted(out.glob('*.csv'))}
    write_json(out/'metadata.json',summary);write_json(ROOT/'reports_v3/time_extension_v4/market_gate_summary.json',summary)


if __name__=='__main__':run()
