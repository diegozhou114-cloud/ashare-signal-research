"""Extend the ORIGINAL stock cohort back to2010; preserve failures/overlap audit."""
import json
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from akshare_source import history
from data_v3 import assemble
from run_research_iteration import digest,write_json
from source_router_v3 import fetch_factors,cross_check

ROOT=Path(__file__).resolve().parent


def run():
    spec_path=ROOT/'research/time_extension_v4.json';spec=json.loads(spec_path.read_text())
    out=ROOT/spec['data']['expanded_snapshot'];base=ROOT/spec['data']['base_snapshot']
    (out/'bars').mkdir(parents=True,exist_ok=True);(out/'raw').mkdir(exist_ok=True)
    if (out/'manifest.json').exists():raise ValueError('Frozen history snapshot already exists')
    u=pd.read_csv(base/'frozen_universe.csv');u=u[~u.symbol.eq('sz000564')]
    u.to_csv(out/'selected_original.csv',index=False)
    records=[]
    # The index supplies the full historical session clock, not just recent bars.
    raw_index=history('sh000300',spec['data']['start'],spec['data']['cutoff'])
    bench=assemble(raw_index,[{'d':'1900-01-01','f':'1'}],spec['data']['cutoff'])
    bench['data_source']=str(raw_index.source.iloc[0])+'_index_no_adjustment'
    bench.to_csv(out/'bars/sh000300.csv',index=False)
    write_json(out/'raw/sh000300.json',dict(source=str(raw_index.source.iloc[0]),
               normalized_raw=json.loads(raw_index.to_json(orient='records',date_format='iso')),
               factor_source='index_no_adjustment'))

    def get(s):
        attempts=[]
        for attempt in range(1,3):
            try:
                raw=history(s,spec['data']['start'],spec['data']['cutoff'])
                factors=fetch_factors(s)
                b=assemble(raw,factors,spec['data']['cutoff'])
                if b.date.duplicated().any() or not np.isfinite(b[['open','high','low','close','volume_shares']]).all().all():raise ValueError('Duplicate/nonfinite history')
                if (b.volume_shares<=0).any():raise ValueError('Nonpositive volume requires suspension audit')
                old=pd.read_csv(base/'bars'/(s+'.csv'),parse_dates=['date'])
                overlap=cross_check(old,raw)
                source=str(raw.source.iloc[0]);b['data_source']=source+'_x_sina_hfq_factor'
                b.to_csv(out/'bars'/(s+'.csv'),index=False)
                write_json(out/'raw'/(s+'.json'),dict(source=source,normalized_raw=json.loads(raw.to_json(orient='records',date_format='iso')),factors=factors))
                attempts.append(dict(attempt=attempt,ok=True))
                return dict(symbol=s,status='success',first=str(b.date.min().date()),last=str(b.date.max().date()),
                            rows=len(b),source=source,overlap_checked=overlap,sha256=digest(out/'bars'/(s+'.csv')),
                            extreme_seasoned_returns=int((b.close.pct_change(fill_method=None).iloc[250:].abs()>.35).sum()),attempts=attempts)
            except Exception as e:attempts.append(dict(attempt=attempt,ok=False,error=str(e)[:250]))
        return dict(symbol=s,status='failed',attempts=attempts)

    with ThreadPoolExecutor(max_workers=4)as pool:
        jobs={pool.submit(get,s):s for s in u.symbol}
        for i,f in enumerate(as_completed(jobs),1):
            records.append(f.result());write_json(out/'download_progress.json',records)
            if i%25==0:print('Long history',i,'/',len(u),'success',sum(r['status']=='success' for r in records),flush=True)
    oldbench=pd.read_csv(base/'bars/sh000300.csv',parse_dates=['date'])
    z=oldbench.merge(bench,on='date',suffixes=('_old','_new'))
    for field in ['raw_open','raw_high','raw_low','raw_close']:
        if (z[field+'_old']-z[field+'_new']).abs().max()>.011:raise ValueError('Benchmark overlap disagreement')
    ok={r['symbol'] for r in records if r['status']=='success'}
    if len(ok)<len(u)*.98:raise RuntimeError('Long-history download coverage below98%; failures preserved, no replacement sampling')
    u[u.symbol.isin(ok)].to_csv(out/'frozen_universe.csv',index=False)
    files={p.name:digest(p)for p in sorted((out/'bars').glob('*.csv'))}
    manifest=dict(retrieved_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
                  spec_sha256=digest(spec_path),original_universe_sha256=digest(base/'frozen_universe.csv'),
                  attempted=len(u),successful=len(ok),failed=len(u)-len(ok),records=records,
                  original_cohort_only=True,cutoff=spec['data']['cutoff'],history_start=spec['data']['start'],
                  historical_st_complete=False,pit_complete=False,files=files,
                  collector_sha256=digest(Path(__file__)),
                  snapshot_fingerprint=__import__('hashlib').sha256(json.dumps(files,sort_keys=True).encode()).hexdigest())
    write_json(out/'manifest.json',manifest)
    print('LONG HISTORY COMPLETE',len(ok),'stocks, index',bench.date.min(),bench.date.max(),flush=True)


if __name__=='__main__':run()
