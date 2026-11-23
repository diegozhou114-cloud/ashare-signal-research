"""Frozen-recipe 2013-2026 rolling diagnostics, never an untouched forward test."""
import argparse
from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import time

import joblib
from lightgbm import LGBMRanker
import numpy as np
import pandas as pd

from model_pipeline_v3 import prepare
from asr_ranker_candidate_v58 import sha, write_new, ranking_arrays, verify_snapshot
from asr_ranker_comparison_v58 import three_way_metrics

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v59_retrospective.json'
PUB = 'reports_v3/asr_v59'
DATA = 'data_research/asr_v59'
MODELS = ['asr', 'ridge', 'asr_ranker_v58']


def committed(name, commit='HEAD'):
    if (ROOT/name).read_bytes() != subprocess.check_output(['git','show',commit+':'+name], cwd=ROOT):
        raise ValueError('Uncommitted input: '+name)


def load_spec():
    committed(SPEC)
    spec = json.loads((ROOT/SPEC).read_text())
    commit = subprocess.check_output(['git','log','-1','--format=%H','--',SPEC], cwd=ROOT).decode().strip()
    committed(SPEC, commit)
    for name, digest in spec['frozen_sha256'].items():
        if sha(ROOT/name) != digest:
            raise ValueError('Changed registered input: '+name)
        if not name.startswith('data_research/'):
            committed(name, commit)
    for name, expected in spec['versions'].items():
        if version(name) != expected:raise ValueError('Different runtime version: '+name)
    return spec, commit


def training_rows(panel, fold):
    rows = panel.loc[panel.date.between(fold['train_start'], fold['train_end']) & panel.liq_ok &
                     panel.target.notna() & panel.label_end.le(fold['last_train_label'])].copy()
    rows = rows.sort_values(['date','symbol']).reset_index(drop=True)
    if len(rows) != fold['train_rows'] or rows.date.nunique() != fold['train_dates']:
        raise ValueError('Original training row/date count mismatch')
    actual = [str(rows.date.min().date()), str(rows.date.max().date()), str(rows.label_end.max().date())]
    expected = [fold[k] for k in ['train_start','train_end','last_train_label']]
    if actual != expected or not rows.label_end.lt(pd.Timestamp(fold['test_start'])).all():
        raise ValueError('Original training clock mismatch or label leakage')
    return rows


def common_features(spec, columns):
    manifest = json.loads((ROOT/spec['feature_manifest']).read_text())
    frames = []
    for record in manifest['results']:
        path = ROOT/spec['feature_root']/record['file']
        if sha(path) != record['sha256'] or record['features'] != columns:
            raise ValueError('Changed causal feature cache: '+record['symbol'])
        # Deliberately do not read the cached forward_ret column.
        frames.append(pd.read_parquet(path, columns=['date','symbol',*columns]))
    features = pd.concat(frames, ignore_index=True)
    canonical = pd.read_parquet(ROOT/spec['canonical_scores'], columns=['date','symbol','asr','ridge'])
    if canonical[['date','symbol']].duplicated().any() or len(canonical) != spec['canonical_score_rows']:
        raise ValueError('Changed original decision identities')
    # Left join is intentional: absent features fail; original risk exclusions must not be reversed.
    joined = canonical.merge(features, on=['date','symbol'], how='left', validate='one_to_one', indicator=True)
    if not joined['_merge'].eq('both').all():
        raise ValueError('Missing shared features; cannot shrink canonical decisions')
    return joined.drop(columns='_merge').sort_values(['date','symbol']).reset_index(drop=True)


def score():
    spec, commit = load_spec()
    public, data = ROOT/PUB/'scoring', ROOT/DATA/'scoring'
    if public.exists() or data.exists():
        raise FileExistsError('Historical scoring reserved; preserve any failure and investigate')
    public.mkdir(parents=True, exist_ok=False);data.mkdir(parents=True, exist_ok=False)
    started = datetime.now(timezone.utc).isoformat();timer = time.monotonic()
    try:
        train_spec = json.loads((ROOT/spec['candidate_training_protocol']).read_text())
        directory, universe = verify_snapshot(train_spec)
        bars = {s:pd.read_csv(directory/'bars'/(s+'.csv'),parse_dates=['date']) for s in universe.symbol}
        bars['sh000300'] = pd.read_csv(directory/'bars/sh000300.csv',parse_dates=['date'])
        panel, columns, _ = prepare(universe, bars, train_spec['data_config'])
        del bars
        if columns != train_spec['features']:
            raise ValueError('Changed training features')
        shared = common_features(spec, columns)
        shared['asr_ranker_v58'] = np.nan
        assigned = pd.Series(False, index=shared.index)
        audits = []
        for record in spec['folds']:
            key, fold = record['key'], record['fold']
            original = joblib.load(ROOT/record['asr'])
            ridge = joblib.load(ROOT/record['ridge'])
            rows = training_rows(panel, fold)
            rows, matrix, labels, groups = ranking_arrays(rows, columns)
            reference = original['model'].__class__(**original['model'].get_params())
            reference.fit(matrix, rows.target)
            if reference.booster_.dump_model()['tree_info'] != original['model'].booster_.dump_model()['tree_info']:
                raise ValueError('Original tree parity failed before candidate fit: '+key)
            model = LGBMRanker(**train_spec['ranker_parameters'])
            model.fit(matrix, labels, group=groups, eval_at=[spec['top_k']])
            if key == '2026-07-01':
                sealed = joblib.load(ROOT/spec['sealed_candidate'])
                if model.booster_.dump_model()['tree_info'] != sealed['model'].booster_.dump_model()['tree_info']:
                    raise ValueError('Last-fold candidate differs from sealed v58')
            path = data/(key+'.joblib')
            joblib.dump(dict(model=model,features=columns,fold=fold,registration_commit=commit,
                             recipe='asr_ranker_v58',diagnostic_only=True),path)
            mask = shared.date.between(fold['test_start'],fold['test_end'])
            if assigned[mask].any():raise ValueError('Overlapping scoring folds')
            x = shared.loc[mask,columns]
            errors = {}
            for name, bundle in [('asr',original),('ridge',ridge)]:
                if bundle['features'] != columns:raise ValueError('Changed original feature schema')
                values = bundle['model'].predict(x)
                error = float(np.max(np.abs(values-shared.loc[mask,name].to_numpy())))
                tolerance = float(np.finfo(np.float32).eps) if name=='ridge' else 0.
                if error > tolerance:raise ValueError('Original expanded-pool score parity failed: '+name+' '+key)
                errors[name] = error
            shared.loc[mask,'asr_ranker_v58'] = model.predict(x)
            assigned.loc[mask] = True
            audit = dict(key=key,training_rows=len(rows),training_dates=len(groups),
                test_rows=int(mask.sum()),original_tree_parity=True,original_score_max_abs_errors=errors,
                model_file=str(path.relative_to(ROOT)),model_sha256=sha(path),
                last_candidate_matches_v58=key=='2026-07-01')
            audits.append(audit);write_new(public/(key+'.json'),audit)
            print('FOLD',key,'train',len(rows),'score',int(mask.sum()),'original parity PASS',flush=True)
        if not assigned.all() or not np.isfinite(shared[MODELS].to_numpy()).all():
            raise ValueError('Missing or nonfinite historical scores')
        path = data/'scores.parquet';shared[['date','symbol',*MODELS]].to_parquet(path,index=False)
        result = dict(started_at=started,finished_at=datetime.now(timezone.utc).isoformat(),
            elapsed_seconds=time.monotonic()-timer,registration_commit=commit,spec_sha256=sha(ROOT/SPEC),
            scoring_rows=len(shared),scoring_dates=shared.date.nunique(),scored_symbols=shared.symbol.nunique(),
            all28_original_tree_parities=True,last_candidate_matches_sealed_v58=True,folds=audits,
            scores_file=str(path.relative_to(ROOT)),scores_sha256=sha(path),
            qualified_win_rate=None,whole_history_net_metrics=None,parameter_search=False,
            untouched_holdout=False,original_outputs_modified=False)
        write_new(public/'manifest.json',result)
        print(json.dumps({k:v for k,v in result.items() if k!='folds'},ensure_ascii=False,indent=2))
        return result
    except Exception as exc:
        write_new(public/'failure.json',dict(started_at=started,failed_at=datetime.now(timezone.utc).isoformat(),
            error=type(exc).__name__+': '+str(exc),registration_commit=commit))
        raise


def quote_rows(decisions, bars, sessions):
    """Exact benchmark legs only; historical price diagnostics do not imply historical registration."""
    days = pd.DatetimeIndex(sessions)
    indices = days.get_indexer(pd.to_datetime(decisions.date))
    if (indices<0).any():raise ValueError('Signal outside preserved benchmark calendar')
    mature = indices+6 < len(days)
    result = decisions[['date','symbol']].copy().reset_index(drop=True)
    result['status'] = 'UNMATURED_EXACT_HORIZON'
    result['hfq_open_return_5'] = np.nan;result['raw_open_return_5'] = np.nan
    active = np.flatnonzero(mature)
    if not len(active):return result
    if bars.date.duplicated().any():raise ValueError('Duplicate source bar dates')
    indexed = bars.set_index('date')
    entry = indexed.reindex(days[indices[active]+1]).reset_index(drop=True)
    exit = indexed.reindex(days[indices[active]+6]).reset_index(drop=True)
    status = np.full(len(active),'QUOTED_EXECUTION_UNRESOLVED',dtype=object)
    missing = ~days[indices[active]+1].isin(indexed.index) | ~days[indices[active]+6].isin(indexed.index)
    status[missing] = 'EXACT_LEG_MISSING'
    def flag(legs, column, value):
        return legs[column].eq(value).fillna(False).to_numpy(dtype=bool) if column in legs else np.zeros(len(legs),dtype=bool)
    bad_source = flag(entry,'source_row_valid',False)|flag(exit,'source_row_valid',False)
    no_trade = (entry.volume.le(0)|exit.volume.le(0)).to_numpy()|flag(entry,'is_suspended',True)|flag(exit,'is_suspended',True)
    risk = flag(entry,'is_st',True)|flag(exit,'is_st',True)
    locked = flag(entry,'limit_locked',True)|flag(exit,'limit_locked',True)
    for mask, reason in [(bad_source,'INVALID_SOURCE_LEG'),(no_trade,'KNOWN_NO_TRADE'),(risk,'KNOWN_RISK_WARNING'),(locked,'KNOWN_LIMIT_LOCKED')]:
        status[(status=='QUOTED_EXECUTION_UNRESOLVED')&mask] = reason
    prices = np.column_stack([entry.open,exit.open,entry.raw_open,exit.raw_open])
    valid = np.isfinite(prices).all(axis=1)&(prices>0).all(axis=1)
    status[(status=='QUOTED_EXECUTION_UNRESOLVED')&~valid] = 'INVALID_PRICE'
    ready = status=='QUOTED_EXECUTION_UNRESOLVED'
    result.loc[active,'status'] = status
    ready_indices = active[ready]
    result.loc[ready_indices,'hfq_open_return_5'] = prices[ready,1]/prices[ready,0]-1
    result.loc[ready_indices,'raw_open_return_5'] = prices[ready,3]/prices[ready,2]-1
    return result


def summarize_cohort(day, frame, targets, sessions, top_k):
    idx = sessions.get_loc(day)
    row = dict(date=day.strftime('%Y-%m-%d'),candidates=len(frame),mature=idx+6<len(sessions),
        status='WAIT_HORIZON' if idx+6>=len(sessions) else 'UNRESOLVED',models={},
        candidate_minus_asr_mean_hfq_quote_return=None,candidate_minus_ridge_mean_hfq_quote_return=None)
    if len(frame)<top_k:
        row['status']='UNDER_REGISTERED_TOP_K';return row
    rankings = {name:frame[['symbol',name]].rename(columns={name:'score'}).sort_values(['score','symbol'],ascending=[False,True]) for name in MODELS}
    target = {r.symbol:dict(hfq_open_return_5=None if pd.isna(r.hfq_open_return_5) else r.hfq_open_return_5,
                           raw_open_return_5=None if pd.isna(r.raw_open_return_5) else r.raw_open_return_5) for r in targets.itertuples()}
    if set(target)!=set(frame.symbol):raise ValueError('Different target denominator')
    metrics = three_way_metrics(rankings,target,top_k)
    row['models']=metrics['models'];row['ready_all_candidate_quotes']=sum(v['hfq_open_return_5'] is not None for v in target.values())
    row['status']='ALL_THREE_TOP_K_QUOTES_READY' if metrics['paired_top_k_quotes_ready'] else row['status']
    for name in ['asr','ridge']:
        key='candidate_minus_'+name+'_mean_hfq_quote_return';row[key]=metrics[key]
    return row


def aggregate(rows):
    mature = [r for r in rows if r['mature']]
    ready = [r for r in mature if r['status']=='ALL_THREE_TOP_K_QUOTES_READY']
    result = dict(planned_cohorts=len(rows),mature_cohorts=len(mature),common_ready_cohorts=len(ready),
        unresolved_mature_cohorts=len(mature)-len(ready),complete_mature_stream=bool(mature) and len(mature)==len(ready),
        strict_model_mean_hfq_quote_return={n:None for n in MODELS},
        strict_candidate_minus_asr_mean_hfq_quote_return=None,strict_candidate_minus_ridge_mean_hfq_quote_return=None,
        ready_cohort_candidate_higher_counts={n:sum(r['candidate_minus_'+n+'_mean_hfq_quote_return']>0 for r in ready) for n in ['asr','ridge']},
        counts_are_conditional_not_probabilities=True,qualified_win_rate=None,whole_history_net_metrics=None)
    if result['complete_mature_stream']:
        for n in MODELS:
            result['strict_model_mean_hfq_quote_return'][n]=float(np.mean([r['models'][n]['top_k_mean_hfq_quote_return'] for r in ready]))
        for n in ['asr','ridge']:
            result['strict_candidate_minus_'+n+'_mean_hfq_quote_return']=float(np.mean([r['candidate_minus_'+n+'_mean_hfq_quote_return'] for r in ready]))
    return result


def quotes():
    spec, commit = load_spec();manifest_name=PUB+'/scoring/manifest.json';committed(manifest_name)
    manifest=json.loads((ROOT/manifest_name).read_text())
    if manifest['spec_sha256']!=sha(ROOT/SPEC) or sha(ROOT/manifest['scores_file'])!=manifest['scores_sha256']:
        raise ValueError('Changed historical scores')
    public,data=ROOT/PUB/'quotes',ROOT/DATA/'quotes'
    if public.exists() or data.exists():raise FileExistsError('Historical quote diagnostics already reserved')
    public.mkdir(parents=True,exist_ok=False);data.mkdir(parents=True,exist_ok=False)
    scores=pd.read_parquet(ROOT/manifest['scores_file'])
    benchmark=pd.read_csv(ROOT/spec['benchmark'],parse_dates=['date'])
    sessions=pd.DatetimeIndex(benchmark.date[benchmark.date.between(spec['evaluation_start'],spec['cutoff'])])
    source=json.loads((ROOT/spec['bars_manifest']).read_text())
    records={r['symbol']:r for r in source['results'] if r['ok']}
    parts=[]
    for symbol, rows in scores.groupby('symbol',sort=True):
        record=records[symbol]['bars'];path=ROOT/spec['feature_root']/record['file']
        if sha(path)!=record['sha256']:raise ValueError('Changed historical quotes: '+symbol)
        parts.append(quote_rows(rows,pd.read_parquet(path),sessions))
    targets=pd.concat(parts,ignore_index=True).sort_values(['date','symbol']).reset_index(drop=True)
    pd.testing.assert_frame_equal(targets[['date','symbol']],scores[['date','symbol']])
    path=data/'targets.parquet';targets.to_parquet(path,index=False)
    score_groups={d:g for d,g in scores.groupby('date')};target_groups={d:g for d,g in targets.groupby('date')}
    empty=scores.iloc[:0];empty_targets=targets.iloc[:0]
    rows=[summarize_cohort(day,score_groups.get(day,empty),target_groups.get(day,empty_targets),sessions,spec['top_k']) for day in sessions[::5]]
    terminal=[summarize_cohort(day,frame,target_groups[day],sessions,spec['top_k']) for day,frame in score_groups.items() if day not in sessions[::5]]
    annual={str(year):aggregate([r for r in rows if r['date'].startswith(str(year))]) for year in sorted({int(r['date'][:4]) for r in rows})}
    result=dict(generated_at=datetime.now(timezone.utc).isoformat(),registration_commit=commit,
        status='RETROSPECTIVE_QUOTES_ONLY_NOT_UNTOUCHED_OR_EXECUTED',spec_sha256=sha(ROOT/SPEC),
        scoring_manifest_sha256=sha(ROOT/manifest_name),start=spec['evaluation_start'],cutoff=spec['cutoff'],
        benchmark_sessions=len(sessions),original_pool_retained_instruments=spec['feature_manifest_instruments'],
        scoring_rows=len(scores),scored_symbols=scores.symbol.nunique(),scheduled_cohorts=len(rows),terminal_secondary_dates=len(terminal),
        target_status_counts={k:int(v) for k,v in targets.status.value_counts().items()},
        target_file=str(path.relative_to(ROOT)),target_sha256=sha(path),
        all_cohorts=aggregate(rows),annual=annual,cohorts=rows,terminal_secondary=terminal,
        parameter_search=False,untouched_holdout=False,significance_claim=False,model_promoted=False,
        qualified_win_rate=None,whole_history_net_metrics=None)
    write_new(public/'diagnostics.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ['cohorts','terminal_secondary']},ensure_ascii=False,indent=2))
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('command',choices=['score','quotes'])
    args=parser.parse_args();score() if args.command=='score' else quotes()
