"""Paired five-session quote diagnostics; no fills, win-rate or model selection."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import subprocess

import numpy as np
import pandas as pd

import asr_comparison_v56 as comparison
from asr_forward_v53 import ROOT,sha,write_json

SPEC=ROOT/'research/asr_v57_cohort_statistics.json'
PUB=ROOT/'reports_v3/asr_v57'


def checked(name,digest):
    path=ROOT/name
    if sha(path)!=digest:raise ValueError('Changed cohort evidence: '+name)
    return path


def committed(path):
    name=str(path.relative_to(ROOT))
    if path.read_bytes()!=subprocess.check_output(['git','show','HEAD:'+name],cwd=ROOT):
        raise ValueError('Uncommitted cohort evidence: '+name)


def load_spec():
    spec=json.loads(SPEC.read_text());committed(SPEC)
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',str(SPEC.relative_to(ROOT))],cwd=ROOT).decode().strip()
    for name,digest in spec['frozen_sha256'].items():checked(name,digest)
    for name in ['asr_cohort_statistics_v57.py','test_cohort_statistics_v57.py']:
        if (ROOT/name).read_bytes()!=subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT):
            raise ValueError('Implementation not frozen before statistics: '+name)
    return spec,commit


def hac_mean_se(values,lags=None):
    """Bartlett HAC for an intercept-only mean, without finite-sample multiplier."""
    x=np.asarray(values,dtype=float)
    if x.ndim!=1 or len(x)<2 or not np.isfinite(x).all():raise ValueError('Need at least two finite paired cohorts')
    n=len(x)
    if lags is None:lags=int(np.floor(4*(n/100.)**(2./9.)))
    if type(lags) is not int or not 0<=lags<n:raise ValueError('Invalid cohort lag count')
    centered=x-x.mean();meat=float(centered@centered)
    for lag in range(1,lags+1):
        meat+=2*(1-lag/(lags+1))*float(centered[lag:]@centered[:-lag])
    if meat < -1e-12*max(1.,float(centered@centered)):raise ValueError('Negative HAC variance beyond rounding tolerance')
    return dict(cohorts=n,lags=lags,standard_error=float(np.sqrt(max(0.,meat))/n),
        finite_sample_multiplier=False,kernel='Bartlett',iid_assumed=False)


def selection_turnover(previous,current,k):
    if previous is None or current is None or len(previous)!=k or len(current)!=k:return None
    if len(set(previous))!=k or len(set(current))!=k:raise ValueError('Duplicate selection identity')
    return 1-len(set(previous)&set(current))/k


def describe_rows(rows,observation_sessions,settings):
    mature=[row for row in rows if row['horizon_status']=='HORIZON_OBSERVED']
    ready=[row for row in mature if row['status']=='PAIRED_QUOTES_READY_EXECUTION_UNRESOLVED']
    result=dict(scheduled_cohorts=len(rows),mature_scheduled_cohorts=len(mature),paired_ready_cohorts=len(ready),
        missing_or_unresolved_mature_cohorts=len(mature)-len(ready),observation_sessions_since_anchor=observation_sessions,
        complete_mature_stream=bool(mature) and len(ready)==len(mature),models={},
        paired_asr_minus_ridge_mean_hfq_quote_return=None,paired_difference_sample_std=None,
        hac_main=None,hac_sensitivity={},uncertainty_status='WAIT_MATURE_COHORTS',
        p_value=None,confidence_interval=None,significance_claim=False,model_promotion_allowed=False,
        qualified_win_rate=None,whole_history_net_metrics=None)
    for name in ['asr','ridge']:
        result['models'][name]=dict(mean_top_k_hfq_quote_return=None,cohort_mean_sample_std=None,
            mean_top_k_raw_quote_return=None,mean_top_k_positive_hfq_quote_fraction=None)
    if not mature:return result
    if len(ready)!=len(mature):
        result['uncertainty_status']='INCOMPLETE_SCHEDULED_STREAM_NO_POOLED_ESTIMATES';return result
    for name in ['asr','ridge']:
        values=np.array([row['models'][name]['mean_hfq_quote_return'] for row in ready])
        result['models'][name]=dict(mean_top_k_hfq_quote_return=float(values.mean()),
            cohort_mean_sample_std=float(values.std(ddof=1)) if len(values)>1 else None,
            mean_top_k_raw_quote_return=float(np.mean([row['models'][name]['mean_raw_quote_return'] for row in ready])),
            mean_top_k_positive_hfq_quote_fraction=float(np.mean([row['models'][name]['positive_hfq_quote_fraction'] for row in ready])))
    differences=np.array([row['paired_difference'] for row in ready])
    result['paired_asr_minus_ridge_mean_hfq_quote_return']=float(differences.mean())
    result['paired_difference_sample_std']=float(differences.std(ddof=1)) if len(differences)>1 else None
    if observation_sessions<settings['minimum_observation_sessions'] or len(differences)<2:
        result['uncertainty_status']='DESCRIPTIVE_ONLY_BELOW_REGISTERED_OBSERVATION_GATE';return result
    result['hac_main']=hac_mean_se(differences)
    result['hac_sensitivity']={str(lag):hac_mean_se(differences,lag) if lag<len(differences) else None
        for lag in settings['sensitivity_lags_cohorts']}
    result['uncertainty_status']='ASYMPTOTIC_SE_DIAGNOSTIC_ONLY_NO_TEST_OR_PROMOTION'
    return result


def verify_snapshot(path,base):
    """Recompute the bound calendar, quote targets and summaries from preserved bars."""
    committed(path);evaluation=json.loads(path.read_text())
    if evaluation['spec_sha256']!=sha(comparison.SPEC):raise ValueError('Wrong comparison rules in evaluation')
    market_path=checked(evaluation['market_file'],evaluation['market_sha256']);committed(market_path)
    market=json.loads(market_path.read_text())
    if market['comparison_spec_sha256']!=evaluation['spec_sha256']:raise ValueError('Wrong market comparison rules')
    capture_path=checked(market['source_capture'],market['source_capture_sha256']);committed(capture_path)
    capture=json.loads(capture_path.read_text());comparison.validate_observation_source(capture,base)
    if capture['finished_at']!=market['observed_at']:raise ValueError('Wrong observation availability time')
    observed=comparison.timestamp(market['observed_at'])
    if observed>datetime.now(timezone.utc):raise ValueError('Future observation')
    generated=comparison.timestamp(evaluation['generated_at'])
    if generated<observed or generated>datetime.now(timezone.utc):raise ValueError('Invalid evaluation availability time')
    evidence=capture['evidence_sha256'];benchmark=market['benchmark']
    if evidence.get(benchmark['file'])!=benchmark['sha256']:raise ValueError('Benchmark not bound to source capture')
    sessions=comparison.calendar_dates(json.loads(checked(benchmark['file'],benchmark['sha256']).read_text()))
    if sessions!=market['sessions'] or sessions[-1]!=evaluation['asof_session'] or sessions[-1]!=market['asof_session']:
        raise ValueError('Changed observed calendar')
    outcomes=capture_path.with_name('outcomes.json');outcome_name=str(outcomes.relative_to(ROOT))
    if sha(outcomes)!=evidence.get(outcome_name):raise ValueError('Changed source outcomes')
    expected={r['symbol']:dict(file=r['bars_file'],sha256=r['bars_sha256']) for r in json.loads(outcomes.read_text()) if r['ok']}
    if expected!=market['bars']:raise ValueError('Changed observation symbols')
    for row in expected.values():
        if evidence.get(row['file'])!=row['sha256']:raise ValueError('Changed source bar identity')
    key=hashlib.sha256(json.dumps(dict(records=evaluation['signal_record_sha256'],market_sha256=evaluation['market_sha256'],
        spec_sha256=evaluation['spec_sha256']),sort_keys=True).encode()).hexdigest()
    if path.parent.name!=key:raise ValueError('Wrong evaluation input key')
    records={};rankings={};targets={};summaries={}
    for summary in evaluation['signals']:
        identity=(summary['signal_date'],summary['scope'])
        if identity in summaries:raise ValueError('Duplicate evaluated signal identity')
        summaries[identity]=summary
    for name,digest in evaluation['signal_record_sha256'].items():
        record_path=checked(name,digest);committed(record_path);record=json.loads(record_path.read_text())
        if comparison.timestamp(record['registered_at'])>generated:raise ValueError('Registration after evaluation')
        identity=(record['signal_date'],record['scope'])
        if identity in records:raise ValueError('Duplicate registered signal identity')
        if record['model_sha256']!=base['model_sha256']:raise ValueError('Changed registered models')
        if sha(record_path.parent/'source_capture.json')!=record['source_capture_sha256']:
            raise ValueError('Changed sealed capture')
        checked(record['source_capture'],record['source_capture_sha256']);checked(record['source_spec'],record['source_spec_sha256'])
        ranks={model:pd.read_csv(checked(row['file'],row['sha256'])) for model,row in record['rankings'].items()}
        symbols=comparison.pair_symbols(ranks,record['signal_date'])
        if len(symbols)!=record['candidates']:raise ValueError('Changed registered candidate count')
        summary=summaries[identity];target_path=checked(summary['targets_file'],summary['targets_sha256']);committed(target_path)
        values=json.loads(target_path.read_text());window=comparison.horizon(record['signal_date'],sessions)
        recomputed={}
        for symbol in symbols:
            bars=None
            if window['status']=='HORIZON_OBSERVED' and symbol in expected:
                row=expected[symbol];bars=pd.read_parquet(checked(row['file'],row['sha256']))
                if bars.date.max()>sessions[-1]:raise ValueError('Bars exceed observed calendar')
            recomputed[symbol]=comparison.quote_target(record,sessions,bars,market['observed_at'])
        if values!=recomputed:raise ValueError('Changed quote target arithmetic')
        expected_summary=dict(signal_date=record['signal_date'],scope=record['scope'],candidates=len(symbols),**window,
            quoted_targets_ready=sum(v['hfq_open_return_5'] is not None for v in values.values()),
            targets_file=summary['targets_file'],targets_sha256=summary['targets_sha256'],
            quote_prediction_diagnostics=comparison.quote_metrics(ranks,values,base['top_k']))
        if summary!=expected_summary:raise ValueError('Changed signal summary')
        records[identity]=record;rankings[identity]=ranks;targets[identity]=values
    if set(records)!=set(summaries):raise ValueError('Unmatched registered and evaluated signals')
    schedule=comparison.cohort_schedule(list(records.values()),sessions)
    if schedule!=evaluation['primary_schedule']:raise ValueError('Changed primary schedule')
    return dict(evaluation_file=str(path.relative_to(ROOT)),evaluation_sha256=sha(path),market_sha256=evaluation['market_sha256'],
        observed_at=market['observed_at'],asof_session=sessions[-1],sessions=sessions,
        records=records,rankings=rankings,targets=targets,schedule=schedule)


def cohort_report(snapshot,settings):
    schedule=snapshot['schedule'];k=settings['top_k'];rows=[]
    prior=None
    for day in schedule['scheduled']:
        identity=(day,'primary_source_complete');window=comparison.horizon(day,snapshot['sessions'])
        record=snapshot['records'].get(identity);selections=None
        row=dict(signal_date=day,horizon_status=window['status'],entry_date=window['entry_date'],exit_date=window['exit_date'],
            status='MISSING_REGISTERED_SIGNAL' if record is None else 'WAIT_FUTURE_SESSIONS',models={},paired_difference=None,
            top_k_overlap=None,execution_status='UNRESOLVED',qualified_win_rate=None)
        if record is not None:
            ranks=snapshot['rankings'][identity];targets=snapshot['targets'][identity]
            selections={name:frame.symbol.head(k).tolist() for name,frame in ranks.items()}
            union=set().union(*(set(values) for values in selections.values()))
            pair_ready=all(len(values)==k for values in selections.values()) and all(
                targets[s]['hfq_open_return_5'] is not None and targets[s]['raw_open_return_5'] is not None for s in union)
            row['top_k_overlap']=len(set(selections['asr'])&set(selections['ridge']))
            if window['status']=='HORIZON_OBSERVED':
                row['status']='PAIRED_QUOTES_READY_EXECUTION_UNRESOLVED' if pair_ready else 'UNRESOLVED_PAIRED_QUOTES'
            for name,selected in selections.items():
                hfq=np.array([targets[s]['hfq_open_return_5'] for s in selected],dtype=float)
                raw=np.array([targets[s]['raw_open_return_5'] for s in selected],dtype=float)
                row['models'][name]=dict(selected_count=len(selected),mean_hfq_quote_return=float(hfq.mean()) if pair_ready else None,
                    mean_raw_quote_return=float(raw.mean()) if pair_ready else None,
                    within_top_k_quote_std=float(hfq.std(ddof=1)) if pair_ready and k>1 else None,
                    positive_hfq_quote_fraction=float((hfq>0).mean()) if pair_ready else None,
                    selection_turnover_from_previous_scheduled_cohort=selection_turnover(prior.get(name) if prior else None,selected,k))
            if pair_ready:row['paired_difference']=row['models']['asr']['mean_hfq_quote_return']-row['models']['ridge']['mean_hfq_quote_return']
        rows.append(row);prior=selections
    anchor=schedule['anchor']
    count=len(snapshot['sessions'])-snapshot['sessions'].index(anchor) if anchor else 0
    secondary=[dict(signal_date=day,scope=scope,candidates=record['candidates'],
        horizon=comparison.horizon(day,snapshot['sessions']),pooled=False)
        for (day,scope),record in snapshot['records'].items() if scope!='primary_source_complete' or day not in schedule['scheduled']]
    return dict(evaluation_file=snapshot['evaluation_file'],evaluation_sha256=snapshot['evaluation_sha256'],
        market_sha256=snapshot['market_sha256'],observed_at=snapshot['observed_at'],asof_session=snapshot['asof_session'],
        primary_anchor=anchor,primary_cohorts=rows,secondary_signals=secondary,
        primary_statistics=describe_rows(rows,count,settings),
        price_diagnostics_only=True,qualified_win_rate=None,whole_history_net_metrics=None)


def canonical_vintages(reports):
    chosen={}
    for report in sorted(reports,key=lambda r:(comparison.timestamp(r['observed_at']),r['market_sha256'],r['evaluation_sha256'])):
        chosen.setdefault(report['asof_session'],report['evaluation_sha256'])
    return chosen


def run():
    settings,commit=load_spec();base,_=comparison.load_spec()
    if base['top_k']!=settings['top_k']:raise ValueError('Changed selected size')
    directory=ROOT/settings['evaluation_root']
    if any(not (path/'evaluation.json').exists() for path in directory.glob('*') if path.is_dir()):
        raise ValueError('Incomplete evaluation must be investigated before statistics')
    paths=sorted(directory.glob('*/evaluation.json'))
    if not paths:raise ValueError('No committed evaluations to summarize')
    snapshots=[verify_snapshot(path,base) for path in paths]
    reports=[cohort_report(snapshot,settings) for snapshot in snapshots]
    canonical=canonical_vintages(reports)
    for report in reports:report['canonical_for_asof']=canonical[report['asof_session']]==report['evaluation_sha256']
    inputs={str(path.relative_to(ROOT)):sha(path) for path in paths}
    key=hashlib.sha256(json.dumps(dict(evaluations=inputs,spec_sha256=sha(SPEC)),sort_keys=True).encode()).hexdigest()
    target=PUB/'cohort_summaries'/key;target.mkdir(parents=True,exist_ok=False)
    result=dict(phase='v57-preregistered-paired-cohort-quote-statistics',generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=commit,spec_sha256=sha(SPEC),evaluation_sha256=inputs,canonical_by_asof=canonical,
        snapshots=reports,snapshots_are_not_independent_samples=True,pooled_across_vintages=False,
        status='PAPER_ONLY_BLOCKED',model_retrained=False,parameter_search=False,new_market_replay=False,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promotion_allowed=False,
        limitation='Equal-weight quote-cohort comparisons and asymptotic HAC standard errors are descriptive. No executable net returns, repeated-look significance or multi-model selection correction is claimed.')
    write_json(target/'summary.json',result);return target/'summary.json'


if __name__=='__main__':print(run())
