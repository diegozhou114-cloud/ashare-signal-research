"""Independent yearly20w accounts using the SAME frozen rolling predictions."""
import json
from pathlib import Path

import pandas as pd

from execution_v3 import _prepare
from research_execution import simulate_batches
from run_research_iteration import digest,write_json

ROOT=Path(__file__).resolve().parent


def run():
    spec_path=ROOT/'research/time_annual_checks_v4.json';spec=json.loads(spec_path.read_text())
    data=ROOT/'data_research/time_extension_v4';manifest=json.loads((data/'manifest.json').read_text())
    out=data/'annual_results';out.mkdir(exist_ok=False)
    bars={}
    for name,sha in manifest['files'].items():
        path=data/'bars'/name
        if digest(path)!=sha:raise ValueError('Mutated history '+name)
        bars[path.stem]=pd.read_csv(path,parse_dates=['date'])
    u=pd.read_csv(data/'frozen_universe.csv');prepared=_prepare(bars,u.symbol.tolist())
    cal=pd.DatetimeIndex(bars['sh000300'].date)
    summary=dict(status='DIAGNOSTIC_ONLY_PIT_ST_BLOCKED',spec_sha256=digest(spec_path),
                 source_sha256={f:digest(ROOT/f) for f in ['run_time_annual_checks.py','research_execution.py','execution_v3.py','audit_research_run.py']},
                 snapshot_fingerprint=manifest['snapshot_fingerprint'],initial_cash_per_year=200000,
                 gross_exposure=1.,continuous_investment_account=False,model_retrained=False,trials=[])
    for name in spec['models']:
        path=data/'results'/(name+'_scores.pkl');pred=pd.read_pickle(path)
        for year in spec['years']:
            sessions=cal[cal.year==year]
            p=pred[pred.date.isin(sessions)][['date','symbol','score']]
            if not len(p):raise ValueError('Missing forecast year '+str(year))
            m,e,o,t=simulate_batches(p,prepared,sessions,int(name[-1]),
                   dict(initial_cash=200000.,gross_exposure=1.,top_k=20,max_position_weight=.05,slippage_bps=5),mode='diagnostic')
            key=f'{name}__{year}'
            for suffix,df in [('equity',e),('orders',o),('batches',t)]:df.to_csv(out/(key+'__'+suffix+'.csv'),index=False)
            summary['trials'].append(dict(id=key,model=name,year=year,metrics=m,forecast_sha256=digest(path)))
        print('Annual checks complete',name,flush=True)
    summary['all_output_sha256']={p.name:digest(p) for p in sorted(out.glob('*.csv'))}
    write_json(out/'metadata.json',summary)
    pub=ROOT/'reports_v3/time_extension_v4';pub.mkdir(exist_ok=True,parents=True)
    write_json(pub/'annual_summary.json',summary)


if __name__=='__main__':run()
