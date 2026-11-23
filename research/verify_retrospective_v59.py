"""Independent dense-calendar shifts and NumPy ranking audit of v59 diagnostics."""
import json
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
from scipy.stats import rankdata

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from asr_retrospective_v59 import load_spec,committed,sha,write_new,MODELS


def same(actual,expected):
    if expected is None:assert actual is None,(actual,expected)
    else:np.testing.assert_allclose(actual,expected,rtol=0,atol=2.e-12)


def independent_targets(decisions,bars,calendar):
    """Construct dense source columns, shift them, then map back to signal dates."""
    b=bars.set_index('date');days=pd.DatetimeIndex(decisions.date)
    dense=b.reindex(calendar)
    exists=pd.Series(calendar.isin(b.index),index=calendar)
    def shifted(series,k):return series.shift(-k).reindex(days).to_numpy()
    entry,exit=1,6
    positions=calendar.get_indexer(days);mature=(len(calendar)-1-positions)>=6
    present=(shifted(exists,entry)==True)&(shifted(exists,exit)==True)
    prices=np.array([shifted(dense[c],k) for c,k in [('open',entry),('open',exit),('raw_open',entry),('raw_open',exit)]]).T
    statuses=np.full(len(days),'UNMATURED_EXACT_HORIZON',dtype=object)
    statuses[mature&~present]='EXACT_LEG_MISSING';statuses[mature&present]='QUOTED_EXECUTION_UNRESOLVED'
    def any_leg(column,value):
        if column not in dense:return np.zeros(len(days),dtype=bool)
        a=shifted(dense[column],entry);z=shifted(dense[column],exit)
        return (a==value)|(z==value)
    source_bad=any_leg('source_row_valid',False)
    volumes=np.array([shifted(dense.volume,entry),shifted(dense.volume,exit)]).T
    masks=[(source_bad,'INVALID_SOURCE_LEG'),
           ((volumes<=0).any(axis=1)|any_leg('is_suspended',True),'KNOWN_NO_TRADE'),
           (any_leg('is_st',True),'KNOWN_RISK_WARNING'),
           (any_leg('limit_locked',True),'KNOWN_LIMIT_LOCKED'),
           (~(np.isfinite(prices).all(axis=1)&(prices>0).all(axis=1)),'INVALID_PRICE')]
    for mask,label in masks:statuses[(statuses=='QUOTED_EXECUTION_UNRESOLVED')&mask]=label
    ready=statuses=='QUOTED_EXECUTION_UNRESOLVED'
    hfq=np.full(len(days),np.nan);raw=hfq.copy()
    hfq[ready]=prices[ready,1]/prices[ready,0]-1;raw[ready]=prices[ready,3]/prices[ready,2]-1
    return statuses,hfq,raw


def check_cohort(row,frame,calendar):
    day=pd.Timestamp(row['date']);assert row['candidates']==len(frame)
    assert row['mature']==(int((calendar>day).sum())>=6)
    if len(frame)<20:
        assert row['status']=='UNDER_REGISTERED_TOP_K';return
    symbols=frame.symbol.to_numpy();choices={}
    for name in MODELS:
        choices[name]=np.lexsort((symbols,-frame[name].to_numpy()))[:20]
    required=np.unique(np.concatenate(list(choices.values())))
    hfq=frame.hfq_open_return_5.to_numpy();ready=np.isfinite(hfq[required]).all()
    assert (row['status']=='ALL_THREE_TOP_K_QUOTES_READY')==ready
    assert row['ready_all_candidate_quotes']==int(np.isfinite(hfq).sum())
    means={}
    for name in MODELS:
        metrics=row['models'][name];selected=hfq[choices[name]]
        assert metrics['selected_count']==20 and metrics['selected_quote_targets_ready']==int(np.isfinite(selected).sum())
        means[name]=float(selected.mean()) if ready else None
        same(metrics['top_k_mean_hfq_quote_return'],means[name])
        same(metrics['top_k_positive_hfq_quote_fraction'],float((selected>0).mean()) if ready else None)
        ic=None
        if np.isfinite(hfq).all() and np.unique(hfq).size>1 and np.unique(frame[name]).size>1:
            ic=float(np.corrcoef(rankdata(frame[name].to_numpy(),method='average'),rankdata(hfq,method='average'))[0,1])
        same(metrics['all_candidate_spearman'],ic)
    for name in ['asr','ridge']:
        same(row['candidate_minus_'+name+'_mean_hfq_quote_return'],means['asr_ranker_v58']-means[name] if ready else None)


def check_aggregate(actual,rows):
    mature=[r for r in rows if r['mature']];ready=[r for r in mature if r['status']=='ALL_THREE_TOP_K_QUOTES_READY']
    assert actual['planned_cohorts']==len(rows) and actual['mature_cohorts']==len(mature)
    assert actual['common_ready_cohorts']==len(ready) and actual['unresolved_mature_cohorts']==len(mature)-len(ready)
    complete=bool(mature) and len(mature)==len(ready);assert actual['complete_mature_stream']==complete
    for name in MODELS:
        expected=sum(r['models'][name]['top_k_mean_hfq_quote_return'] for r in ready)/len(ready) if complete else None
        same(actual['strict_model_mean_hfq_quote_return'][name],expected)
    for name in ['asr','ridge']:
        key='candidate_minus_'+name+'_mean_hfq_quote_return'
        same(actual['strict_'+key],sum(r[key] for r in ready)/len(ready) if complete else None)
        assert actual['ready_cohort_candidate_higher_counts'][name]==sum(r[key]>0 for r in ready)
    assert actual['counts_are_conditional_not_probabilities'] and actual['qualified_win_rate'] is None


def run():
    spec,commit=load_spec();pub=ROOT/'reports_v3/asr_v59'
    manifest=json.loads((pub/'scoring/manifest.json').read_text())
    report=json.loads((pub/'quotes/diagnostics.json').read_text())
    assert sha(ROOT/manifest['scores_file'])==manifest['scores_sha256']
    assert sha(ROOT/report['target_file'])==report['target_sha256']
    assert report['registration_commit']==manifest['registration_commit']==commit
    assert report['scoring_manifest_sha256']==sha(pub/'scoring/manifest.json')
    for row in manifest['folds']:
        assert row['original_tree_parity'] and sha(ROOT/row['model_file'])==row['model_sha256']
        bundle=joblib.load(ROOT/row['model_file'])
        assert pd.Timestamp(bundle['fold']['last_train_label'])<pd.Timestamp(bundle['fold']['test_start'])
        params=bundle['model'].get_params()
        original_recipe=json.loads((ROOT/spec['candidate_training_protocol']).read_text())['ranker_parameters']
        assert all(params[k]==v for k,v in original_recipe.items())
    assert len(manifest['folds'])==28 and manifest['last_candidate_matches_sealed_v58']
    final=joblib.load(ROOT/manifest['folds'][-1]['model_file']);sealed=joblib.load(ROOT/spec['sealed_candidate'])
    assert final['model'].booster_.dump_model()['tree_info']==sealed['model'].booster_.dump_model()['tree_info']
    scores=pd.read_parquet(ROOT/manifest['scores_file']);targets=pd.read_parquet(ROOT/report['target_file'])
    original=pd.read_parquet(ROOT/spec['canonical_scores'],columns=['date','symbol','asr','ridge'])
    pd.testing.assert_frame_equal(scores[['date','symbol','asr','ridge']],original,check_exact=True)
    pd.testing.assert_frame_equal(scores[['date','symbol']],targets[['date','symbol']],check_exact=True)
    benchmark=pd.read_csv(ROOT/spec['benchmark'],parse_dates=['date'])
    calendar=pd.DatetimeIndex(benchmark.date[benchmark.date.between(spec['evaluation_start'],spec['cutoff'])])
    source=json.loads((ROOT/spec['bars_manifest']).read_text())
    sources={r['symbol']:r['bars'] for r in source['results'] if r['ok']}
    target_groups={s:g for s,g in targets.groupby('symbol',sort=False)}
    verified=0
    for symbol,decisions in scores.groupby('symbol',sort=True):
        row=sources[symbol];path=ROOT/spec['feature_root']/row['file'];assert sha(path)==row['sha256']
        status,hfq,raw=independent_targets(decisions,pd.read_parquet(path),calendar)
        actual=target_groups[symbol]
        np.testing.assert_array_equal(status,actual.status.to_numpy())
        np.testing.assert_allclose(hfq,actual.hfq_open_return_5.to_numpy(),rtol=0,atol=0,equal_nan=True)
        np.testing.assert_allclose(raw,actual.raw_open_return_5.to_numpy(),rtol=0,atol=0,equal_nan=True)
        verified+=len(decisions)
    joined=scores.merge(targets,on=['date','symbol'],validate='one_to_one')
    groups={d:g for d,g in joined.groupby('date')};empty=joined.iloc[:0]
    assert [r['date'] for r in report['cohorts']]==[d.strftime('%Y-%m-%d') for d in calendar[::5]]
    for row in report['cohorts']+report['terminal_secondary']:
        check_cohort(row,groups.get(pd.Timestamp(row['date']),empty),calendar)
    assert {r['date'] for r in report['terminal_secondary']}=={d.strftime('%Y-%m-%d') for d in groups if d not in calendar[::5]}
    check_aggregate(report['all_cohorts'],report['cohorts'])
    for year,aggregate in report['annual'].items():check_aggregate(aggregate,[r for r in report['cohorts'] if r['date'].startswith(year)])
    assert report['target_status_counts']=={k:int(v) for k,v in targets.status.value_counts().items()}
    old=json.loads((ROOT/'reports_v3/asr_v57/preservation_verification.json').read_text())['checked_sha256']
    for name,digest in old.items():assert sha(ROOT/name)==digest,name
    for p in (ROOT/'reports_v3/asr_v58').rglob('*'):
        if p.is_file():committed(str(p.relative_to(ROOT)))
    assert report['untouched_holdout'] is False and not report['model_promoted'] and report['qualified_win_rate'] is None
    result=dict(status='PASS_INDEPENDENT_RETROSPECTIVE_QUOTE_AUDIT_NOT_FORWARD_OR_EXECUTED',
        registration_commit=commit,all28_original_tree_parities=True,last_candidate_matches_v58=True,
        shared_decision_rows_exactly_preserved=len(scores),targets_independently_recomputed=verified,
        historical_quote_scored_symbols=int(scores.symbol.nunique()),primary_cohorts=len(report['cohorts']),
        terminal_secondary_dates=len(report['terminal_secondary']),
        original_history_files_preserved=len(old),v58_forward_artifacts_unchanged=True,
        aggregate_denominators_and_nulls_checked=True,verifier_sha256=sha(Path(__file__)),
        untouched_holdout=False,model_promoted=False,qualified_win_rate=None,whole_history_net_metrics=None)
    write_new(pub/'verification.json',result);print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':run()
