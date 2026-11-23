"""Daily-source registry and observed-session diagnostics, retaining the v55 seal."""
from datetime import date,datetime,time,timedelta,timezone
import hashlib
import json
import shutil
import subprocess

import joblib
import numpy as np
import pandas as pd

from asr_forward_v53 import ROOT,LOCAL,sha,write_json,current_session,main_board

SPEC=ROOT/'research/asr_v56_comparison.json'
PUB=ROOT/'reports_v3/asr_comparison_v56'


def checked(path,digest):
    path=ROOT/path
    if sha(path)!=digest:raise ValueError('Changed evidence: '+str(path))
    return path


def timestamp(text):
    value=datetime.fromisoformat(text)
    if value.tzinfo is None:raise ValueError('Timezone required')
    return value


def load_spec():
    spec=json.loads(SPEC.read_text())
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',str(SPEC.relative_to(ROOT))],cwd=ROOT).decode().strip()
    if SPEC.read_bytes()!=subprocess.check_output(['git','show',commit+':'+str(SPEC.relative_to(ROOT))],cwd=ROOT):
        raise ValueError('Uncommitted comparison rules')
    for name,digest in spec['frozen_sha256'].items():
        checked(name,digest)
        if not name.startswith('data_research/') and (ROOT/name).read_bytes()!=subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT):
            raise ValueError('Uncommitted comparison implementation: '+name)
    return spec,commit


def pair_symbols(rankings,day):
    if set(rankings)!={'asr','ridge'}:raise ValueError('Both models required')
    common=None
    for frame in rankings.values():
        if frame.empty or not frame.date.eq(day).all() or not frame.symbol.map(main_board).all():
            raise ValueError('Invalid signal identity/date')
        if frame.symbol.duplicated().any() or not np.isfinite(frame.score.to_numpy()).all():
            raise ValueError('Duplicate identities or invalid scores')
        expected=frame.sort_values(['score','symbol'],ascending=[False,True]).symbol.tolist()
        if frame.symbol.tolist()!=expected:raise ValueError('Ranking order changed')
        symbols=set(frame.symbol)
        if common is not None and symbols!=common:raise ValueError('Different candidate sets')
        common=symbols
    return sorted(common)


def register_signal(capture_path,source_spec_path):
    spec,commit=load_spec()
    capture_path=ROOT/capture_path;source_spec_path=ROOT/source_spec_path
    capture=json.loads(capture_path.read_text());source=json.loads(source_spec_path.read_text())
    day=capture['signal_date'];now=datetime.now(timezone.utc)
    current_session(day,now)
    generated=timestamp(capture['generated_at'] if 'generated_at' in capture else capture['finished_at'])
    current_session(day,generated)
    if generated.astimezone(LOCAL).date().isoformat()!=day or generated>now+timedelta(seconds=5):
        raise ValueError('Wrong signal availability time')
    if sha(source_spec_path)!=capture['spec_sha256']:raise ValueError('Changed original source rules')
    source_commit=capture['registration_commit']
    if source_spec_path.read_bytes()!=subprocess.check_output(['git','show',source_commit+':'+str(source_spec_path.relative_to(ROOT))],cwd=ROOT):
        raise ValueError('Source rules not frozen in the original registration')
    phase=capture['phase'];profile=spec['source_profiles'].get(phase)
    if profile is None:raise ValueError('Unregistered capture type')
    validate_observation_source(capture,spec)
    if source['frozen_sha256'].get(profile['implementation'])!=profile['sha256']:
        raise ValueError('Unregistered capture implementation')
    if source['models']!=spec['models']:raise ValueError('Different frozen models')
    scope=profile['scope']
    if scope=='primary_source_complete':
        if not capture.get('full_pool_capture_complete') or not capture.get('rankings_generated'):
            raise ValueError('Incomplete capture cannot enter primary stream')
    elif capture.get('counts_as_primary_complete_cohort') or capture.get('full_pool_capture_complete'):
        raise ValueError('Diagnostic scope changed')
    matrix_path=checked(capture['common_input']['file'],capture['common_input']['sha256'])
    matrix=pd.read_parquet(matrix_path)
    rankings={}
    for name,row in capture['rankings'].items():
        if source['frozen_sha256'].get(spec['models'][name]['file'])!=spec['model_sha256'][name]:
            raise ValueError('Original model weight hash changed')
        if row.get('model_sha256',spec['model_sha256'][name])!=spec['model_sha256'][name]:
            raise ValueError('Capture model identity changed')
        if row['common_input_sha256']!=capture['common_input']['sha256']:raise ValueError('Different model inputs')
        rankings[name]=pd.read_csv(checked(row['file'],row['sha256']))
        if (ROOT/row['file']).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+row['file']],cwd=ROOT):
            raise ValueError('Signal ranking must be committed before registration')
        bundle=joblib.load(checked(spec['models'][name]['file'],spec['model_sha256'][name]))
        columns=bundle['features']
        if any(matrix[c].dtype!=np.dtype('float32') for c in columns):raise ValueError('Changed feature precision')
        expected=matrix[['symbol']].assign(score=bundle['model'].predict(matrix[columns])).sort_values(['score','symbol'],ascending=[False,True])
        if expected.symbol.tolist()!=rankings[name].symbol.tolist():raise ValueError('Ranking differs from frozen model')
        np.testing.assert_allclose(rankings[name].score,expected.score,rtol=1e-12,atol=1e-14)
    symbols=pair_symbols(rankings,day)
    if symbols!=sorted(matrix.symbol) or len(symbols)!=len(matrix):raise ValueError('Feature/ranking identity mismatch')
    if capture_path.read_bytes()!=subprocess.check_output(['git','show','HEAD:'+str(capture_path.relative_to(ROOT))],cwd=ROOT):
        raise ValueError('Source capture must be committed')
    target=PUB/'signals'/(day+'__'+scope)
    target.mkdir(parents=True,exist_ok=False)
    shutil.copyfile(capture_path,target/'source_capture.json')
    record=dict(signal_date=day,scope=scope,registered_at=now.isoformat(),source_generated_at=generated.isoformat(),
        comparison_registration_commit=commit,comparison_spec_sha256=sha(SPEC),
        source_capture=str(capture_path.relative_to(ROOT)),source_capture_sha256=sha(capture_path),
        source_spec=str(source_spec_path.relative_to(ROOT)),source_spec_sha256=sha(source_spec_path),
        common_input=capture['common_input'],candidates=len(symbols),rankings={},model_sha256=spec['model_sha256'],
        original_requested=capture.get('requested',capture.get('name_eligible_requested')),
        original_source_failed=capture.get('source_failed'),qualified_win_rate=None,whole_history_net_metrics=None)
    record['universe_scope']=capture['universe_scope']
    record['full_current_exchange_universe']=False
    for name,row in capture['rankings'].items():
        path=target/(name+'_ranking.csv');shutil.copyfile(ROOT/row['file'],path)
        record['rankings'][name]=dict(file=str(path.relative_to(ROOT)),sha256=sha(path))
    write_json(target/'record.json',record)
    return record


def calendar_dates(payload):
    rows=payload['rows'] if isinstance(payload,dict) else payload
    dates=[str(row[0]) for row in rows]
    if not dates or dates!=sorted(set(dates)):raise ValueError('Missing, duplicate or unordered benchmark dates')
    for value in dates:
        if date.fromisoformat(value).isoformat()!=value:raise ValueError('Invalid benchmark date')
    return dates


def calendar_extension(previous,current):
    if current[-1]<previous[-1]:raise ValueError('Observation calendar regressed')
    first=max(previous[0],current[0]);last=min(previous[-1],current[-1])
    if first>last:raise ValueError('No overlapping benchmark evidence')
    if [d for d in previous if first<=d<=last]!=[d for d in current if first<=d<=last]:
        raise ValueError('Previously observed benchmark sessions changed')


def validate_observation_source(capture,spec):
    profile=spec['observation_specs'].get(capture['phase'])
    if profile is None:raise ValueError('Unregistered observation source')
    if 'daily_profile' not in profile:
        checked(profile['file'],profile['sha256'])
        if capture['spec_sha256']!=profile['sha256']:raise ValueError('Observation source contract changed')
        return
    frozen=checked(profile['daily_profile'],profile['sha256'])
    expected=json.loads(frozen.read_text())
    source_path=checked(capture['source_spec'],capture['spec_sha256']);source=json.loads(source_path.read_text())
    canonical='research/asr_daily_contracts/'+capture['signal_date']+'/baostock_v56.json'
    if capture['source_spec']!=canonical:raise ValueError('Wrong daily source contract date/path')
    if source_path.read_bytes()!=subprocess.check_output(['git','show',capture['registration_commit']+':'+canonical],cwd=ROOT):
        raise ValueError('Daily source contract was not frozen in its registration')
    if source.get('profile_file')!=profile['daily_profile'] or source.get('profile_sha256')!=profile['sha256']:
        raise ValueError('Different daily source profile')
    if source.get('signal_date')!=capture['signal_date'] or source.get('phase')!=capture['phase']:
        raise ValueError('Different source date/phase')
    prepared=timestamp(source['prepared_at']);started=timestamp(capture['started_at'])
    if prepared>started or prepared.astimezone(LOCAL).date().isoformat()!=capture['signal_date']:
        raise ValueError('Daily source contract prepared after capture or on another date')
    current_session(capture['signal_date'],prepared)
    if any(source.get(k)!=v for k,v in expected.items() if k!='phase'):
        raise ValueError('Daily source rules differ from frozen profile')


def observe_capture(capture_path):
    spec,commit=load_spec();path=ROOT/capture_path;capture=json.loads(path.read_text())
    validate_observation_source(capture,spec)
    if path.read_bytes()!=subprocess.check_output(['git','show','HEAD:'+str(path.relative_to(ROOT))],cwd=ROOT):
        raise ValueError('Observation source capture must be committed')
    observed=timestamp(capture['finished_at']);now=datetime.now(timezone.utc)
    if observed>now+timedelta(seconds=5):raise ValueError('Observation from future')
    evidence=capture['evidence_sha256']
    benchmarks=[name for name in evidence if name.startswith('data_research/') and name.endswith('/benchmark.json')]
    if len(benchmarks)!=1:raise ValueError('Need exactly one preserved benchmark')
    benchmark=checked(benchmarks[0],evidence[benchmarks[0]])
    sessions=calendar_dates(json.loads(benchmark.read_text()))
    if sessions[-1]!=capture['signal_date'] or sessions[-1]>observed.astimezone(LOCAL).date().isoformat():
        raise ValueError('Stale/future observation calendar')
    outcome_path=path.with_name('outcomes.json')
    if evidence.get(str(outcome_path.relative_to(ROOT)))!=sha(outcome_path):raise ValueError('Changed original source outcomes')
    outcomes=json.loads(outcome_path.read_text())
    bars={}
    for row in outcomes:
        if not row['ok']:continue
        name,digest=row['bars_file'],row['bars_sha256']
        if evidence.get(name)!=digest:raise ValueError('Bars not bound to original capture')
        checked(name,digest)
        if row['symbol'] in bars:raise ValueError('Duplicate observation identity')
        bars[row['symbol']]=dict(file=name,sha256=digest)
    directory=PUB/'observations';directory.mkdir(parents=True,exist_ok=True)
    for previous in [*(ROOT/name for name in spec['legacy_markets']),*directory.glob('*.json')]:
        old=json.loads(previous.read_text());calendar_extension(old['sessions'],sessions)
    result=dict(observed_at=observed.isoformat(),asof_session=sessions[-1],sessions=sessions,
        source_capture=str(path.relative_to(ROOT)),source_capture_sha256=sha(path),
        benchmark=dict(file=str(benchmark.relative_to(ROOT)),sha256=sha(benchmark)),bars=bars,
        comparison_registration_commit=commit,comparison_spec_sha256=sha(SPEC),qualified_win_rate=None)
    target=directory/(sha(path)+'.json');write_json(target,result)
    return target


def horizon(day,sessions):
    if day not in sessions:return dict(status='WAIT_SIGNAL_IN_CALENDAR',entry_date=None,exit_date=None,future_sessions_observed=0)
    future=sessions[sessions.index(day)+1:]
    return dict(status='HORIZON_OBSERVED' if len(future)>=6 else 'WAIT_FUTURE_SESSIONS',
        entry_date=future[0] if future else None,exit_date=future[5] if len(future)>=6 else None,
        future_sessions_observed=len(future))


def quote_target(record,sessions,bars,observed_at):
    window=horizon(record['signal_date'],sessions)
    target=dict(window,hfq_open_return_5=None,raw_open_return_5=None,execution_status='UNRESOLVED',qualified_win_rate=None)
    if window['status']!='HORIZON_OBSERVED':return target
    entry,exit=window['entry_date'],window['exit_date']
    entry_open=datetime.combine(date.fromisoformat(entry),time(9,30),tzinfo=LOCAL)
    exit_open=datetime.combine(date.fromisoformat(exit),time(9,30),tzinfo=LOCAL)
    if timestamp(record['source_generated_at'])>=entry_open or timestamp(record['registered_at'])>=entry_open:
        raise ValueError('Signal registered after entry opening')
    if timestamp(observed_at)<exit_open:raise ValueError('Exit quote not yet observable')
    if bars is None or not {entry,exit}.issubset(set(bars.date)):
        target['status']='UNRESOLVED_EXACT_BAR_MISSING';return target
    if bars.date.duplicated().any():raise ValueError('Duplicate symbol dates')
    legs=bars.set_index('date').loc[[entry,exit]]
    if (legs.volume<=0).any() or ('tradestatus' in legs and legs.tradestatus.astype(str).eq('0').any()):
        target.update(status='UNRESOLVED_KNOWN_NO_TRADE',execution_status='KNOWN_NO_TRADE');return target
    if 'isST' in legs and legs.isST.astype(str).eq('1').any():
        target.update(status='UNRESOLVED_FUTURE_RISK_STATE',execution_status='KNOWN_RISK_WARNING');return target
    if 'limit_locked' in legs and legs.limit_locked.eq(True).any():
        target.update(status='UNRESOLVED_LIMIT_LOCKED',execution_status='KNOWN_LIMIT_LOCKED');return target
    prices=legs[['open','raw_open']].to_numpy(dtype=float)
    if not np.isfinite(prices).all() or (prices<=0).any():
        target['status']='UNRESOLVED_INVALID_PRICE';return target
    target.update(status='QUOTED_PRICE_TARGET_READY_EXECUTION_UNRESOLVED',
        hfq_open_return_5=float(prices[1,0]/prices[0,0]-1),raw_open_return_5=float(prices[1,1]/prices[0,1]-1))
    return target


def quote_metrics(rankings,targets,top_k=20):
    selected={name:frame.symbol.head(top_k).tolist() for name,frame in rankings.items()}
    required=set().union(*(set(values) for values in selected.values()))
    paired_ready=bool(required) and all(targets[s]['hfq_open_return_5'] is not None for s in required)
    result=dict(top_k=top_k,paired_top_k_quotes_ready=paired_ready,models={},qualified_win_rate=None,whole_history_net_metrics=None)
    for name,frame in rankings.items():
        rows=[targets[s] for s in selected[name]]
        all_ready=all(targets[s]['hfq_open_return_5'] is not None for s in frame.symbol)
        values=dict(selected_count=len(rows),selected_quote_targets_ready=sum(r['hfq_open_return_5'] is not None for r in rows),
            top_k_mean_hfq_quote_return=None,top_k_positive_hfq_quote_fraction=None,all_candidate_spearman=None)
        if paired_ready:
            returns=np.array([r['hfq_open_return_5'] for r in rows]);values['top_k_mean_hfq_quote_return']=float(returns.mean())
            values['top_k_positive_hfq_quote_fraction']=float((returns>0).mean())
        returns_all=pd.Series([targets[s]['hfq_open_return_5'] for s in frame.symbol])
        if all_ready and frame.score.nunique()>1 and returns_all.nunique()>1:
            correlation=pd.Series(frame.score.to_numpy()).corr(returns_all,method='spearman')
            values['all_candidate_spearman']=None if pd.isna(correlation) else float(correlation)
        result['models'][name]=values
    result['paired_asr_minus_ridge_mean_quote_return']=(result['models']['asr']['top_k_mean_hfq_quote_return']-
        result['models']['ridge']['top_k_mean_hfq_quote_return']) if paired_ready else None
    return result


def cohort_schedule(records,sessions):
    primary={r['signal_date'] for r in records if r['scope']=='primary_source_complete'}
    if not primary:return dict(anchor=None,scheduled=[],missing_signals=[],primary_captured_days=0)
    anchor=min(primary)
    if anchor not in sessions:raise ValueError('Primary anchor absent from benchmark')
    scheduled=sessions[sessions.index(anchor)::5]
    return dict(anchor=anchor,scheduled=scheduled,missing_signals=[d for d in scheduled if d not in primary],primary_captured_days=len(primary))


def evaluate(market_path):
    spec,commit=load_spec();market_path=ROOT/market_path;market=json.loads(market_path.read_text())
    if market_path.read_bytes()!=subprocess.check_output(['git','show','HEAD:'+str(market_path.relative_to(ROOT))],cwd=ROOT):
        raise ValueError('Market bundle must be committed before evaluation')
    if market['comparison_spec_sha256']!=sha(SPEC):raise ValueError('Market comparison contract changed')
    observed=timestamp(market['observed_at'])
    if observed>datetime.now(timezone.utc)+timedelta(seconds=5):raise ValueError('Future market observations')
    capture_path=checked(market['source_capture'],market['source_capture_sha256'])
    capture=json.loads(capture_path.read_text());validate_observation_source(capture,spec)
    if capture['finished_at']!=market['observed_at']:raise ValueError('Changed original observation time')
    if capture['evidence_sha256'].get(market['benchmark']['file'])!=market['benchmark']['sha256']:
        raise ValueError('Benchmark not bound to original capture')
    outcomes=json.loads(capture_path.with_name('outcomes.json').read_text())
    if capture['evidence_sha256'].get(str(capture_path.with_name('outcomes.json').relative_to(ROOT)))!=sha(capture_path.with_name('outcomes.json')):
        raise ValueError('Changed original source outcomes')
    expected={r['symbol']:dict(file=r['bars_file'],sha256=r['bars_sha256']) for r in outcomes if r['ok']}
    if market['bars']!=expected:raise ValueError('Market symbols or bars differ from original capture')
    for row in expected.values():
        if capture['evidence_sha256'].get(row['file'])!=row['sha256']:raise ValueError('Bars not bound to original capture')
    benchmark=checked(market['benchmark']['file'],market['benchmark']['sha256'])
    sessions=calendar_dates(json.loads(benchmark.read_text()))
    if sessions!=market['sessions'] or sessions[-1]!=market['asof_session']:raise ValueError('Market calendar changed')
    paths=sorted([*(checked(name,digest) for name,digest in spec['legacy_signal_records'].items()),
                  *(PUB/'signals').glob('*/record.json')])
    if any(not (p/'record.json').exists() for p in (PUB/'signals').glob('*') if p.is_dir()):
        raise ValueError('Incomplete signal registration must be investigated before evaluation')
    if not paths:raise ValueError('No sealed signals')
    record_hashes={str(p.relative_to(ROOT)):sha(p) for p in paths}
    key=hashlib.sha256(json.dumps(dict(records=record_hashes,market_sha256=sha(market_path),spec_sha256=sha(SPEC)),sort_keys=True).encode()).hexdigest()
    target=PUB/'evaluations'/key
    if target.exists():raise FileExistsError('Evaluation input already exists: '+key)
    summaries=[];records=[]
    for path in paths:
        record=json.loads(path.read_text());records.append(record)
        if str(path.relative_to(ROOT)) not in spec['legacy_signal_records'] and record['comparison_spec_sha256']!=sha(SPEC):
            raise ValueError('Changed registered comparison rules')
        if record['model_sha256']!=spec['model_sha256']:raise ValueError('Changed registered model identities')
        if path.read_bytes()!=subprocess.check_output(['git','show','HEAD:'+str(path.relative_to(ROOT))],cwd=ROOT):
            raise ValueError('Signal registration must be committed before evaluation')
        if sha(path.parent/'source_capture.json')!=record['source_capture_sha256']:
            raise ValueError('Sealed source capture changed')
        checked(record['source_capture'],record['source_capture_sha256']);checked(record['source_spec'],record['source_spec_sha256'])
        rankings={name:pd.read_csv(checked(row['file'],row['sha256'])) for name,row in record['rankings'].items()}
        symbols=pair_symbols(rankings,record['signal_date']);window=horizon(record['signal_date'],sessions)
        if len(symbols)!=record['candidates']:raise ValueError('Changed sealed candidate count')
        values={}
        for symbol in symbols:
            bars=None
            if window['status']=='HORIZON_OBSERVED' and symbol in market['bars']:
                row=market['bars'][symbol];bars=pd.read_parquet(checked(row['file'],row['sha256']))
                if bars.date.max()>market['asof_session']:raise ValueError('Bars exceed observed session')
            values[symbol]=quote_target(record,sessions,bars,market['observed_at'])
        label_path=target/(path.parent.name+'_targets.json')
        if not target.exists():target.mkdir(parents=True,exist_ok=False)
        write_json(label_path,values)
        summary=dict(signal_date=record['signal_date'],scope=record['scope'],candidates=len(symbols),**window,
            quoted_targets_ready=sum(v['hfq_open_return_5'] is not None for v in values.values()),
            targets_file=str(label_path.relative_to(ROOT)),targets_sha256=sha(label_path),
            quote_prediction_diagnostics=quote_metrics(rankings,values,spec['top_k']))
        summaries.append(summary)
    result=dict(phase='v56-daily-source-prospective-comparison-maturity',generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=commit,spec_sha256=sha(SPEC),market_file=str(market_path.relative_to(ROOT)),market_sha256=sha(market_path),
        asof_session=market['asof_session'],signal_record_sha256=record_hashes,signals=summaries,
        primary_schedule=cohort_schedule(records,sessions),minimum_primary_observation_sessions=120,
        status='PAPER_ONLY_BLOCKED',new_market_replay=False,model_retrained=False,parameter_search=False,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promotion_allowed=False,
        limitation='Quote-return prediction diagnostics are not fills, account profit or a qualified win rate; each observation vintage remains separate.')
    write_json(target/'evaluation.json',result)
    return target/'evaluation.json'


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='action',required=True)
    command=sub.add_parser('register');command.add_argument('--capture',required=True);command.add_argument('--source-spec',required=True)
    command=sub.add_parser('observe');command.add_argument('--capture',required=True)
    command=sub.add_parser('evaluate');command.add_argument('--market',required=True)
    args=parser.parse_args()
    if args.action=='register':print(json.dumps(register_signal(args.capture,args.source_spec),ensure_ascii=False,indent=2))
    elif args.action=='observe':print(observe_capture(args.capture))
    else:print(evaluate(args.market))
