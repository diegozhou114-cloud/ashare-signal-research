"""Freeze original cache plus preregistered SH/SZ samples; no production writes."""
import hashlib
import json
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from akshare_source import history, name_state
from data_sources import is_main
from data_v3 import assemble, _get
from source_router_v3 import fetch_factors

ROOT = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    spec = json.loads((ROOT/'research/expansion_v3.json').read_text())
    base = ROOT/spec['data']['base_snapshot']
    out = ROOT/spec['data']['expanded_snapshot']
    out.mkdir(exist_ok=False)
    (out/'bars').mkdir(); (out/'raw').mkdir()
    u = pd.read_csv(ROOT/'data/universe_all.csv')
    original = pd.read_csv(base/'frozen_universe.csv')
    u = u[u.symbol.map(is_main)&~u.symbol.isin(original.symbol)&u.name.map(name_state).eq('normal_name')].copy()
    u['sample_key'] = u.symbol.map(lambda s: hashlib.sha256(f"{spec['seed']}|{s}".encode()).hexdigest())
    added = pd.concat([u[u.symbol.str.startswith(x)].sort_values('sample_key').head(spec['data']['new_symbols_per_exchange']) for x in ['sh','sz']])
    added.to_csv(out/'selected_additional.csv',index=False)
    for p in (base/'bars').glob('*.csv'):
        shutil.copy2(p,out/'bars'/p.name)
    records = []

    def download(s):
        attempts = []
        try:
            raw = history(s,'2020-01-01',spec['data']['cutoff'])
            source = str(raw.source.iloc[0]); attempts.append(dict(source=source,ok=True))
        except Exception as e:
            attempts.append(dict(source='akshare_eastmoney_raw',ok=False,error=str(e)[:180]))
            raw = pd.DataFrame(_get('https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData',
                                    dict(symbol=s,scale=240,ma='no',datalen=1500)).json())
            source = 'sina_raw'; attempts.append(dict(source=source,ok=True))
        factors = fetch_factors(s)
        b = assemble(raw,factors,spec['data']['cutoff'])
        if b.date.duplicated().any() or len(b)<260 or not np.isfinite(b[['open','high','low','close','volume_shares']]).all().all():
            raise ValueError('History short/duplicate/nonfinite')
        if (b.volume_shares<=0).any():
            raise ValueError('Nonpositive volume requires suspension audit')
        b['data_source'] = source+'_x_sina_hfq_factor'
        (out/'raw'/(s+'.json')).write_text(json.dumps(dict(source=source,raw=json.loads(raw.to_json(orient='records',date_format='iso')),factors=factors),ensure_ascii=False))
        b.to_csv(out/'bars'/(s+'.csv'),index=False)
        return dict(symbol=s,status='success',rows=len(b),first=str(b.date.min().date()),last=str(b.date.max().date()),
                    source=source,sha256=sha(out/'bars'/(s+'.csv')),attempts=attempts,
                    extreme_seasoned_returns=int((b.close.pct_change(fill_method=None).iloc[250:].abs()>.35).sum()))

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs={pool.submit(download,s):s for s in added.symbol}
        for i,f in enumerate(as_completed(jobs),1):
            try: rec=f.result()
            except Exception as e: rec=dict(symbol=jobs[f],status='failed',error=str(e)[:300])
            records.append(rec)
            (out/'download_progress.json').write_text(json.dumps(records,ensure_ascii=False,indent=2))
            if i%10==0: print('Expanded download',i,'/',len(added),'success',sum(x['status']=='success' for x in records),flush=True)
    successful={r['symbol'] for r in records if r['status']=='success'}
    pd.concat([original,added[added.symbol.isin(successful)].drop(columns='sample_key')]).to_csv(out/'frozen_universe.csv',index=False)
    manifest=dict(retrieved_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
                  spec_sha256=sha(ROOT/'research/expansion_v3.json'),selection_input_sha256=sha(ROOT/'data/universe_all.csv'),
                  base_snapshot_fingerprint=json.loads((base/'data_audit.json').read_text())['snapshot_fingerprint'],
                  attempted=len(added),successful=len(successful),failed=len(added)-len(successful),records=records,
                  historical_st_complete=False,pit_complete=False,cutoff=spec['data']['cutoff'],
                  files={p.name:sha(p) for p in sorted((out/'bars').glob('*.csv'))})
    manifest['snapshot_fingerprint']=hashlib.sha256(json.dumps(manifest['files'],sort_keys=True).encode()).hexdigest()
    (out/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    print('Finished',len(successful),'new stocks; failures retained',flush=True)


if __name__=='__main__':
    main()
