"""Batch research scores from the content-checked expanded-universe cache."""
import argparse
import json
import time

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_replay_v8 import DATA, SPEC, PUBLISH, calendar, load_fold, verified_manifest


def screen(name='asr'):
    started=time.monotonic();sessions=calendar();asof=sessions[-1]
    verified_manifest()
    manifest=json.loads((DATA/'feature_manifest.json').read_text())
    if manifest['spec_sha256'] != sha(SPEC):raise ValueError('Changed screening spec')
    if manifest['universe_requested'] != 3490 or manifest['collection_manifest_sha256'] != sha(DATA/'manifest.json'):
        raise ValueError('Screening cache is not from the completed registered collection')
    frames=[]
    expected=dict(features=sha(ROOT/'feature_engine.py'),pipeline=sha(ROOT/'asr_replay_v8.py'))
    for record in manifest['results']:
        path=DATA/record['file'];keys=record['input_hashes']
        if any(keys[k] != v for k,v in expected.items()):
            raise ValueError('Changed feature implementation')
        if sha(path) != record['sha256']:raise ValueError('Changed feature cache')
        frames.append(pd.read_parquet(path,filters=[('date','==',asof)]))
    p=pd.concat(frames,ignore_index=True)
    start=pd.Timestamp(year=asof.year,month=1 if asof.month<=6 else 7,day=1)
    bundle,fold=load_fold('lightgbm_full66_h5' if name=='asr' else 'linear_full66_h5',start,sessions)
    p['score']=bundle['model'].predict(p[bundle['features']])
    p=p.sort_values(['score','symbol'],ascending=[False,True])
    ranking=p[['date','symbol','score','turnover20']]
    target=PUBLISH/('screen_'+name+'_'+str(asof.date())+'.csv')
    ranking.to_csv(target,index=False)
    result=dict(name=name,asof=str(asof.date()),candidates=len(ranking),seconds=time.monotonic()-started,
        ranking=str(target.relative_to(ROOT)),sha256=sha(target),model=fold,
        feature_manifest_sha256=sha(DATA/'feature_manifest.json'),
        status='RESEARCH_ONLY_HISTORICAL_SNAPSHOT',target_weights_published=False,
        limitation='Scores are not win probabilities; this snapshot is not current live market data')
    dump(target.with_suffix('.json'),result)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--model',choices=['asr','ridge'],default='asr')
    print(json.dumps(screen(p.parse_args().model),ensure_ascii=False))
