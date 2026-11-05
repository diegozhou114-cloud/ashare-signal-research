"""Expanded-universe, frozen-fold replay. All outputs remain diagnostic research."""
import os
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')
os.environ.setdefault('OMP_NUM_THREADS', '1')
os.environ.setdefault('VECLIB_MAXIMUM_THREADS', '1')

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import time

import joblib
import numpy as np
import pandas as pd

from asr_reference_ingest import ROOT, dump, sha
from asr_universe_v8 import DATA, SPEC, load_intervals, load_spec
from audit_research_run import audit
from execution_v3 import _prepare
from feature_engine import make_features
from research_execution import simulate_batches

PUBLISH = ROOT/'reports_v3/asr_v8'
OLD = ROOT/'data_research/time_extension_v4'


def calendar():
    p = OLD/'bars/sh000300.csv'
    old = json.loads((OLD/'manifest.json').read_text())
    if sha(p) != old['files'][p.name]:
        raise ValueError('Changed benchmark calendar')
    frame = pd.read_csv(p, parse_dates=['date'])
    spec = load_spec()
    return pd.DatetimeIndex(frame.date[frame.date.between(spec['evaluation_start'], spec['cutoff'])])


def feature_rows(b, symbol, sessions, spec):
    """Features only see inside-boundary observations; labels never select candidates."""
    b = b[b.candidate_interval].reset_index(drop=True)
    b=b.copy()
    b['volume']=(b.volume_shares if 'volume_shares' in b else b.volume)/100
    x = make_features(b)
    columns = x.columns.tolist()
    amount = b.amount.rolling(20).mean()
    eligible = (b.source_row_valid & b.is_st.eq(False) & b.is_suspended.eq(False) &
                b.volume.gt(0) & amount.ge(30000000) & (np.arange(len(b)) >= 250))
    schedule = sessions[::spec['execution']['horizon']].union(sessions[-1:])
    keep = eligible & b.date.isin(schedule)
    # The legacy models were fitted on float32 causal66; preserve that input precision.
    x = x.astype('float32')
    x['date'], x['symbol'] = b.date, symbol
    x['turnover20'] = amount
    aligned = b.set_index('date').open.reindex(sessions)
    future = aligned.shift(-6)/aligned.shift(-1)-1
    x['forward_ret'] = b.date.map(future)
    return x.loc[keep].reset_index(drop=True), columns


def feature_job(args):
    record, sessions, spec = args
    source = DATA/record['bars']['file']
    if sha(source) != record['bars']['sha256']:
        raise ValueError('Mutated normalized bars')
    keys = dict(bars=record['bars']['sha256'], spec=sha(SPEC),
                features=sha(ROOT/'feature_engine.py'), pipeline=sha(Path(__file__)))
    key = hashlib.sha256(json.dumps(keys, sort_keys=True).encode()).hexdigest()
    directory = DATA/'features'/record['symbol']
    directory.mkdir(parents=True, exist_ok=True)
    target, meta = directory/(key+'.parquet'), directory/(key+'.json')
    cached = target.exists() and meta.exists()
    if cached:
        saved = json.loads(meta.read_text())
        if saved['input_hashes'] != keys or saved['sha256'] != sha(target):
            raise ValueError('Mutated feature cache')
    else:
        b = pd.read_parquet(source)
        x, columns = feature_rows(b, record['symbol'], sessions, spec)
        temporary = target.with_suffix('.tmp.parquet')
        x.to_parquet(temporary, index=False, compression='zstd')
        temporary.replace(target)
        saved = dict(input_hashes=keys, sha256=sha(target), rows=len(x), features=columns)
        dump(meta, saved)
    return dict(symbol=record['symbol'], file=str(target.relative_to(DATA)), cached=cached, **saved)


def verified_manifest(source_complete_subset=False):
    if source_complete_subset:
        from asr_subset_v8 import verified_subset
        return verified_subset()
    m = json.loads((DATA/'manifest.json').read_text())
    if not m['complete'] or m['requested'] != 3490 or m['spec_sha256'] != sha(SPEC):
        raise ValueError('Incomplete/changed full-universe collection manifest')
    if m['identity_sha256'] != sha(ROOT/load_spec()['identity_intervals']):
        raise ValueError('Changed identity membership')
    if m['collector_sha256'] != sha(ROOT/'asr_universe_v8.py'):
        raise ValueError('Changed collector')
    if len(m['results']) != 3490 or len({v['symbol'] for v in m['results']}) != 3490:
        raise ValueError('Missing/duplicate collection outcomes')
    for value in m['results']:
        if value['ok']:
            for item in value['receipts']+[value['bars']]:
                if sha(DATA/item['file']) != item['sha256']:
                    raise ValueError('Changed receipt or bars '+item['file'])
    return m


def build_features(manifest, sessions):
    spec = load_spec()
    records = [v for v in manifest['results'] if v['ok'] and v['symbol'] not in spec['excluded_quality']]
    started = time.monotonic()
    with ProcessPoolExecutor(max_workers=spec['compute_workers']) as pool:
        result = list(pool.map(feature_job, [(v, sessions, spec) for v in records], chunksize=8))
    elapsed = time.monotonic()-started
    manifest_path=DATA/('subset_manifest.json' if manifest.get('scope')==
                       'SOURCE_COMPLETE_INTERIM_SUBSET_NOT_FULL_MARKET' else 'manifest.json')
    dump(DATA/'feature_manifest.json', dict(spec_sha256=sha(SPEC), seconds=elapsed,
         cached=sum(x['cached'] for x in result), symbols=len(result), results=result,
         universe_requested=manifest.get('requested'),
         collection_manifest_sha256=sha(manifest_path) if manifest_path.exists() else None))
    print('FEATURES', len(result), 'rows', sum(x['rows'] for x in result), 'seconds', elapsed, flush=True)
    return result, elapsed


def load_fold(name, start, sessions):
    path = OLD/'results/models'/(name+'_'+str(start.date())+'.joblib')
    meta = json.loads((OLD/'results/metadata.json').read_text())
    expected = meta['all_output_sha256']['models/'+path.name]
    if sha(path) != expected:
        raise ValueError('Changed historical fitted model')
    bundle = joblib.load(path)
    f = bundle['fold']
    if (pd.Timestamp(f['last_train_label']) >= pd.Timestamp(f['test_start']) or
            pd.Timestamp(f['train_end']) >= pd.Timestamp(f['test_start'])):
        raise ValueError('Model training overlaps test labels')
    expected_dates = sessions[(sessions >= start) & (sessions < start+pd.DateOffset(months=6))]
    if str(expected_dates[0].date()) != f['test_start'] or str(expected_dates[-1].date()) != f['test_end']:
        raise ValueError('Historical fold does not match evaluation clock')
    return bundle, dict(file=str(path.relative_to(ROOT)), sha256=expected, **f)


def predict_folds(panel, columns, sessions):
    outputs, folds = [], []
    for start in pd.date_range('2013-01-01', load_spec()['cutoff'], freq='2QS-JAN'):
        end = start+pd.DateOffset(months=6)
        p = panel[panel.date.ge(start) & panel.date.lt(end)].copy()
        for name in load_spec()['models']:
            bundle, info = load_fold(name, start, sessions)
            if bundle['features'] != columns:
                raise ValueError('Historical model feature order mismatch')
            score_name = 'asr' if name.startswith('lightgbm') else 'ridge'
            p[score_name] = bundle['model'].predict(p[columns])
            folds.append(dict(name=score_name, **info))
        outputs.append(p[['date','symbol','forward_ret','asr','ridge']])
        print('PREDICT', str(start.date()), len(p), flush=True)
    return pd.concat(outputs, ignore_index=True), folds


def top_predictions(frame, name, sessions, cohort=None):
    p = frame[frame.date.isin(sessions[::5])]
    if cohort is not None:
        p = p[p.symbol.isin(cohort)]
    p = p[['date','symbol',name]].rename(columns={name:'score'})
    p = p[np.isfinite(p.score)].sort_values(['date','score','symbol'], ascending=[True,False,True])
    return p.groupby('date', sort=False).head(20).reset_index(drop=True)


def paired_bootstrap(left, right, sessions, seed=20261105, repeats=1000):
    """Resample common calendar blocks, preserving within-date cross-stock dependence."""
    def totals(t):
        x=t[t.closed].copy();x['win']=x.net_return.gt(0).astype(int)
        return x.groupby('entry_date').agg(wins=('win','sum'), n=('win','size')).reindex(sessions, fill_value=0).to_numpy()
    a, b = totals(left), totals(right)
    rng = np.random.default_rng(seed)
    block = 20
    differences=[]
    for _ in range(repeats):
        starts=rng.integers(0,len(sessions)-block+1,size=int(np.ceil(len(sessions)/block)))
        indices=(starts[:,None]+np.arange(block)).ravel()[:len(sessions)]
        x, y=a[indices].sum(axis=0), b[indices].sum(axis=0)
        if x[1] and y[1]:differences.append(x[0]/x[1]-y[0]/y[1])
    x,y=a.sum(axis=0),b.sum(axis=0)
    return dict(left_minus_right_win_rate=float(x[0]/x[1]-y[0]/y[1]) if x[1] and y[1] else None,
                ci95=np.quantile(differences,[.025,.975]).tolist() if differences else None, repetitions=len(differences),
                block_sessions=block, note='Diagnostic closed batches; same calendar blocks, not independent stocks')


def coverage(manifest, features, original, sessions):
    counts=features.groupby('date').agg(scoreable=('symbol','size'))
    counts['original_scoreable']=features[features.symbol.isin(original)].groupby('date').size()
    pool=pd.read_csv(ROOT/'reports_v3/asr_v7/daily_candidate_counts.csv',parse_dates=['date']).set_index('date')
    daily=pool.join(counts).reset_index()
    daily.to_csv(PUBLISH/'coverage_by_date.csv',index=False)
    rows=[]
    latest={s for s in features.loc[features.date.eq(sessions[-1]),'symbol']}
    any_scores=set(features.symbol)
    for v in manifest['results']:
        dates=pd.read_parquet(DATA/v['bars']['file'],columns=['date']).date if v['ok'] else pd.Series(dtype='datetime64[ns]')
        rows.append(dict(symbol=v['symbol'], downloaded=v['ok'], skipped=v.get('skipped',False),
            original=v['symbol'] in original, rows=v.get('rows',0),
            first=str(dates.min().date()) if len(dates) else None,last=str(dates.max().date()) if len(dates) else None,
            st_rows=v.get('st_rows'),unknown_st_rows=v.get('unknown_st_rows'),
            invalid_rows=v.get('invalid_rows'),scoreable_any=v['symbol'] in any_scores,
            scoreable_at_cutoff=v['symbol'] in latest,
            reason=v.get('reason','') if v.get('skipped') else
                   ('' if v['ok'] else v.get('error',v.get('attempts',[{}])[-1].get('error','')))))
    pd.DataFrame(rows).to_csv(PUBLISH/'coverage_by_symbol.csv',index=False)
    return dict(requested=manifest['requested'], downloaded=manifest['successful'],
        failed=manifest['failed'], skipped=manifest.get('skipped',0), bars=manifest.get('bars',sum(v.get('rows',0) for v in manifest['results'])),
        original_codes=len(original), downloaded_original=sum(v['ok'] and v['symbol'] in original for v in manifest['results']),
        scoreable_ever=len(any_scores), scoreable_at_cutoff=len(latest),
        first_signal=counts.iloc[0].to_dict(),last_cutoff=counts.iloc[-1].to_dict(),
        candidate_codes_at_cutoff=int(pool.loc[sessions[-1],'candidate_codes']),
        scheduled_signal_dates=len(sessions[::5]), historical_st_complete=False, strict_pit_qualified=False)


def speed_benchmark(features, columns, sessions):
    """Same rows/weights: single-row calls vs vector prediction, including exact ranking check."""
    start = pd.Timestamp('2026-07-01')
    bundle,_ = load_fold('lightgbm_full66_h5',start,sessions)
    x=features[features.date.eq(sessions[-1])].sort_values('symbol')
    t=time.monotonic();one=np.array([bundle['model'].predict(x.loc[[i],columns])[0] for i in x.index]);single=time.monotonic()-t
    t=time.monotonic();batch=bundle['model'].predict(x[columns]);batched=time.monotonic()-t
    if not np.allclose(one,batch,rtol=1e-12,atol=1e-12):raise ValueError('Batch prediction changed scores')
    order=lambda a:np.lexsort((x.symbol.to_numpy(),-a))
    if not np.array_equal(order(one),order(batch)):raise ValueError('Batch prediction changed ranking')
    return dict(rows=len(x),single_row_predict_seconds=single,batch_predict_seconds=batched,
                speedup=single/batched,max_abs_score_error=float(np.max(np.abs(one-batch))),ranking_equal=True)


def run(source_complete_subset=False):
    global PUBLISH
    if source_complete_subset:PUBLISH=ROOT/'reports_v3/asr_v8/source_complete_subset'
    started=time.monotonic();spec=load_spec();sessions=calendar();manifest=verified_manifest(source_complete_subset)
    manifest_path=DATA/('subset_manifest.json' if source_complete_subset else 'manifest.json')
    PUBLISH.mkdir(parents=True,exist_ok=True)
    out=DATA/('results_source_complete_subset' if source_complete_subset else 'results');out.mkdir(exist_ok=False)
    original=set(pd.read_csv(OLD/'frozen_universe.csv').symbol)-set(spec['excluded_quality'])
    records,feature_seconds=build_features(manifest,sessions)
    t=time.monotonic();panel=pd.concat([pd.read_parquet(DATA/r['file']) for r in records],ignore_index=True)
    read_seconds=time.monotonic()-t
    columns=records[0]['features']
    if not panel.symbol.isin(original).any():
        raise ValueError('No scoreable original baseline: check source coverage and share/lot units before comparison')
    cov=coverage(manifest,panel,original,sessions)
    speed=speed_benchmark(panel,columns,sessions)
    speed.update(feature_build_or_cache_seconds=feature_seconds,feature_cache_read_seconds=read_seconds,
                 feature_cache_hits=sum(v['cached'] for v in records),feature_stocks=len(records))
    pred,folds=predict_folds(panel,columns,sessions)
    pred.to_parquet(out/'predictions.parquet',index=False,compression='zstd')
    del panel
    selections={(cohort,name):top_predictions(pred,name,sessions,original if cohort=='original599' else None)
                for cohort in ['original599','expanded'] for name in ['asr','ridge']}
    symbols=set().union(*(set(p.symbol) for p in selections.values()))
    # Only selected instruments need a ledger frame; all predictions remain persisted for audit.
    frames={v['symbol']:pd.read_parquet(DATA/v['bars']['file']) for v in manifest['results']
            if v['ok'] and v['symbol'] in symbols}
    prepared=_prepare(frames,sorted(symbols));del frames
    runs,years,transactions=[],[],{}
    for (cohort,name),p in selections.items():
        p.to_csv(out/(cohort+'__'+name+'__selection.csv'),index=False)
        for slip in spec['execution']['slippage_bps']:
            config={k:v for k,v in spec['execution'].items() if k not in ['horizon','slippage_bps','mode','settlement']}
            config['slippage_bps']=slip
            metrics,e,o,b=simulate_batches(p,prepared,sessions,5,config,mode='diagnostic')
            b['entry_date']=pd.to_datetime(b.entry_date)
            ident=cohort+'__'+name+'__'+str(slip)+'bps'
            for suffix,x in [('equity',e),('orders',o),('batches',b)]:x.to_csv(out/(ident+'__'+suffix+'.csv'),index=False)
            runs.append(dict(id=ident,cohort=cohort,name=name,slippage_bps=slip,metrics=metrics))
            if slip==5:
                transactions[(cohort,name)]=b
                for year,g in b.groupby(b.entry_date.dt.year):
                    done=g[g.closed]
                    ys=e[e.date.dt.year.eq(year)]
                    before=e.loc[e.date.lt(ys.date.min()),'nav']
                    base=before.iloc[-1] if len(before) else 1.
                    years.append(dict(cohort=cohort,name=name,year=int(year),closed=len(done),
                        win_rate=float(done.net_return.gt(0).mean()) if len(done) else None,
                        mean_net_return=float(done.net_return.mean()) if len(done) else None,
                        account_year_return=float(ys.nav.iloc[-1]/base-1),open_batches=int((~g.closed).sum())))
            print('REPLAY',ident,'closed',metrics['closed_batches'],'win',metrics['win_rate'],flush=True)
    comparisons={}
    for cohort in ['original599','expanded']:
        comparisons[cohort+'_asr_minus_ridge']=paired_bootstrap(transactions[(cohort,'asr')],transactions[(cohort,'ridge')],sessions)
    for name in ['asr','ridge']:
        comparisons[name+'_expanded_minus_original']=paired_bootstrap(transactions[('expanded',name)],transactions[('original599',name)],sessions)
    pd.DataFrame(years).to_csv(PUBLISH/'yearly_5bps.csv',index=False)
    accuracy=[]
    for cohort in ['original599','expanded']:
        p=pred[pred.date.isin(sessions[::5])]
        if cohort=='original599':p=p[p.symbol.isin(original)]
        for name in ['asr','ridge']:
            ic=p.groupby('date').apply(lambda g:g[name].corr(g.forward_ret,method='spearman') if g.forward_ret.notna().sum()>2 else np.nan,include_groups=False)
            accuracy.append(dict(cohort=cohort,name=name,signal_dates=len(ic),
                mean_scheduled_rank_ic=float(ic.mean()),prediction_rows=len(p),future_label_rows=int(p.forward_ret.notna().sum())))
    result=dict(name='asr',status='DIAGNOSTIC_ONLY_SOURCE_COMPLETE_SUBSET_NOT_FULL_MARKET' if source_complete_subset else 'DIAGNOSTIC_ONLY_EXPANDED_UNIVERSE_PIT_SETTLEMENT_BLOCKED',
        spec_sha256=sha(SPEC),manifest_sha256=sha(manifest_path),coverage=cov,
        full_market_comparison=not source_complete_subset,
        subset_spec_sha256=sha(ROOT/'research/asr_v8_source_complete_subset.json') if source_complete_subset else None,
        feature_version='unchanged causal66; no factors added',model_retrained=False,
        versions={name:version(name) for name in ['numpy','pandas','pyarrow','joblib','scikit-learn','lightgbm','baostock','akshare','mini-racer']},
        model_policy='original historical fold weights applied to both universes, not a retrained all-market model',
        model_folds=folds,runs=runs,comparisons=comparisons,accuracy=accuracy,speed=speed,
        source_sha256={p:sha(ROOT/p) for p in ['asr_universe_v8.py','asr_replay_v8.py','feature_engine.py','research_execution.py','execution_v3.py']+(['asr_subset_v8.py'] if source_complete_subset else [])},
        frozen_model_sha256=sha(ROOT/'models_v3/bundle.joblib'),
        qualification=dict(strict_pit_qualified=False,real_cash_settlement=False,live_trading_approved=False,
            qualified_live_win_rate=None,limitations=[
            'Reconstructed identity envelopes and provider isST are not complete contemporaneous PIT or exit-risk evidence',
            'All collection failures and invalid rows retained; no claim of complete free-source coverage',
            'Old models were trained on the original cap-selected cohort; expanded cohort tests transfer, not full-market training',
            'v3 synthetic HFQ shares, assumed commission/fees and daily gap guard are NOT v7 real settlement or actual fill evidence',
            'Delisted overdue positions are not forced liquidated; stale marks are not recovery values',
            'Primary-backed aliases restrict selection boundaries, but this ledger does not transfer physical holdings across code changes',
            '2013-2026 already-observed development history is not a fresh forward test']),
        seconds=time.monotonic()-started,all_output_sha256={p.name:sha(p) for p in out.iterdir() if p.is_file()})
    dump(out/'metadata.json',result)
    result['ledger_audit']=audit(out)
    dump(PUBLISH/'summary.json',result)
    dump(PUBLISH/'speed.json',speed)
    dump(PUBLISH/'ledger_audit.json',result['ledger_audit'])
    print('COMPLETE',result['seconds'],flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--source-complete-subset',action='store_true')
    run(parser.parse_args().source_complete_subset)
