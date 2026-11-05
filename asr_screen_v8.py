"""Batch research scores from the content-checked expanded-universe cache."""
import argparse
import json
import time

import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_replay_v8 import DATA, SPEC, PUBLISH, calendar, load_fold, verified_manifest
from asr_universe_v8 import load_spec


def checked_feature_records(manifest, collection, collection_path):
    if manifest['spec_sha256'] != sha(SPEC):raise ValueError('Changed screening spec')
    if (manifest['universe_requested'] != collection['requested'] or
            manifest['collection_manifest_sha256'] != sha(collection_path)):
        raise ValueError('Screening cache is not from the completed registered collection')
    bars={v['symbol']:v['bars']['sha256'] for v in collection['results']
          if v['ok'] and v['symbol'] not in load_spec()['excluded_quality']}
    records=manifest['results']
    if len(records)!=len(bars) or {v['symbol'] for v in records}!=set(bars):
        raise ValueError('Missing/duplicate screening instruments')
    expected=dict(spec=sha(SPEC),features=sha(ROOT/'feature_engine.py'),pipeline=sha(ROOT/'asr_replay_v8.py'))
    for record in records:
        keys=record['input_hashes']
        if keys['bars']!=bars[record['symbol']] or any(keys[k]!=v for k,v in expected.items()):
            raise ValueError('Changed feature inputs or implementation')
        if sha(DATA/record['file'])!=record['sha256']:raise ValueError('Changed feature cache')
    return records


def screen(name='asr',source_complete_subset=False):
    started=time.monotonic();sessions=calendar();asof=sessions[-1]
    collection=verified_manifest(source_complete_subset)
    collection_path=DATA/('subset_manifest.json' if source_complete_subset else 'manifest.json')
    manifest=json.loads((DATA/'feature_manifest.json').read_text())
    frames=[]
    for record in checked_feature_records(manifest,collection,collection_path):
        frames.append(pd.read_parquet(DATA/record['file'],filters=[('date','==',asof)]))
    p=pd.concat(frames,ignore_index=True)
    start=pd.Timestamp(year=asof.year,month=1 if asof.month<=6 else 7,day=1)
    bundle,fold=load_fold('lightgbm_full66_h5' if name=='asr' else 'linear_full66_h5',start,sessions)
    p['score']=bundle['model'].predict(p[bundle['features']])
    p=p.sort_values(['score','symbol'],ascending=[False,True])
    ranking=p[['date','symbol','score','turnover20']]
    publish=PUBLISH/'source_complete_subset' if source_complete_subset else PUBLISH
    target=publish/('screen_'+name+'_'+str(asof.date())+'.csv')
    ranking.to_csv(target,index=False)
    result=dict(name=name,asof=str(asof.date()),candidates=len(ranking),seconds=time.monotonic()-started,
        ranking=str(target.relative_to(ROOT)),sha256=sha(target),model=fold,
        feature_manifest_sha256=sha(DATA/'feature_manifest.json'),
        scope=collection.get('scope','FULL_REGISTERED_UNIVERSE'),
        status='RESEARCH_ONLY_HISTORICAL_SNAPSHOT',target_weights_published=False,
        limitation='Scores are not win probabilities; this snapshot is not current live market data')
    dump(target.with_suffix('.json'),result)
    return result


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--model',choices=['asr','ridge'],default='asr')
    p.add_argument('--source-complete-subset',action='store_true');args=p.parse_args()
    print(json.dumps(screen(args.model,args.source_complete_subset),ensure_ascii=False))
