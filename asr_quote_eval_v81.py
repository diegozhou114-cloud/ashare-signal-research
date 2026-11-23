"""Observe original signal identities and evaluate exact H1/H3/H5 quotes.

Quote diagnostics never create fills, net account returns, or trading win rates.
"""
import argparse
from datetime import datetime, time, timezone
import hashlib
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_forward_v53 import LOCAL, current_session
from asr_forward_akshare_v80 import checked, committed, current_context, read, target_window
from asr_market_data import ASRDataClient


def stamp(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError('Timezone required')
    return result


def load_profile(path):
    committed(ROOT / path)
    profile = read(path)
    for name,digest in profile['frozen_sha256'].items():
        checked(name,digest)
        if not name.startswith('data_research/'):
            committed(ROOT / name)
    return profile


def signal_inputs(profile):
    signal = read(profile['signal'])
    committed(ROOT / profile['signal'])
    if signal['phase'] != 'v80-current-screened-three-model-forward-seal':
        raise ValueError('Unregistered signal type')
    forward = read(checked(signal['protocol'],signal['protocol_sha256']))
    for path,digest in forward['frozen_sha256'].items():
        checked(path,digest)
    panel = pd.read_parquet(checked(signal['common_input']['file'],signal['common_input']['sha256']))
    if panel.symbol.duplicated().any() or not panel.date.eq(signal['signal_date']).all() or len(panel) != signal['candidates']:
        raise ValueError('Changed original candidate matrix')
    rankings,common_columns = {},None
    if set(signal['rankings']) != {'asr','ridge','asr_ranker_v58'}:
        raise ValueError('All three sealed models required')
    for name,item in signal['rankings'].items():
        frame = pd.read_csv(checked(item['file'],item['sha256']))
        model_path = forward['models'][name]
        bundle = joblib.load(checked(model_path,item['model_sha256']))
        columns = bundle['features']
        if common_columns is not None and list(columns) != common_columns:
            raise ValueError('Different three-model feature lists')
        common_columns = list(columns)
        if len(columns) != 66 or any(panel[c].dtype != np.dtype('float32') for c in columns):
            raise ValueError('Changed model inputs')
        expected = panel[['date','symbol','turnover20']].assign(score=bundle['model'].predict(panel[columns]))
        expected = expected.sort_values(['score','symbol'],ascending=[False,True]).reset_index(drop=True)
        pd.testing.assert_frame_equal(frame,expected,check_exact=False,rtol=1e-14,atol=1e-14)
        if item['common_input_sha256'] != signal['common_input']['sha256']:
            raise ValueError('Different ranking denominator')
        rankings[name] = frame
    return signal,rankings,sorted(panel.symbol.tolist())


def calendar_extension(previous,current):
    if not previous or current != sorted(set(current)) or current[:len(previous)] != previous:
        raise ValueError('Observed benchmark history changed or regressed')
    for day in current:
        if datetime.fromisoformat(day).date().isoformat() != day:
            raise ValueError('Noncanonical session date')


def bound_context(contract):
    """Bind calendar, universe and raw receipts to the separately sealed audit."""
    protocol = contract['context_protocol']
    context = read(protocol); public = ROOT / context['report_directory']
    paths = [protocol,str((public / 'summary.json').relative_to(ROOT)),str((public / 'context_audit.json').relative_to(ROOT))]
    for path in paths:
        checked(path,contract['frozen_sha256'][path]); committed(ROOT / path)
    _,benchmark,audit = current_context(dict(day=contract['day'],context_protocol=protocol))
    checked(audit['current_universe'],contract['frozen_sha256'][audit['current_universe']])
    summary = read(public / 'summary.json')
    evidence = {str((Path(context['data_directory']) / path)):digest for path,digest in summary['source_files_sha256'].items()}
    for path,digest in evidence.items():
        checked(path,digest)
    bench = next(r for r in summary['results'] if r['job'].startswith('benchmark_') and r['ok'])
    return benchmark,audit,dict(file=bench['benchmark'],sha256=bench['benchmark_sha256']),evidence


def cache_sources(contract,signal):
    if not contract['source_capture']:
        return {}
    path = contract['source_capture']
    checked(path,contract['frozen_sha256'][path]); committed(ROOT / path)
    capture = read(path)
    if capture['signal_date'] != contract['day'] or capture['phase'] != signal['phase'] or not capture['source_complete']:
        raise ValueError('Only complete same-day captured quotes may be reused')
    path = capture['sources_file']
    checked(path,capture['sources_sha256']); checked(path,contract['frozen_sha256'][path]); committed(ROOT / path)
    rows = read(path); cache = {r['symbol']:r for r in rows}
    if len(cache) != len(rows):
        raise ValueError('Duplicate source cache identities')
    return cache


def observation_paths(day):
    return (ROOT / 'data_research/asr_v81/observations' / day,
            ROOT / 'reports_v3/asr_v81/observations' / day,
            ROOT / 'research/asr_daily_contracts' / day / 'akshare_observation_v81.json')


def prepare(profile_path,day,context_protocol,source_capture=None,factor_profile=None,maximum_http_requests=0):
    current_session(day,datetime.now(timezone.utc))
    profile = load_profile(profile_path)
    signal,_,symbols = signal_inputs(profile)
    if day < signal['signal_date'] or not 0 <= maximum_http_requests <= 7*len(symbols):
        raise ValueError('Invalid observation date or budget')
    _,benchmark,audit = current_context(dict(day=day,context_protocol=context_protocol))
    calendar_extension(signal['benchmark_sessions'],benchmark.date.tolist())
    if source_capture:
        source = read(source_capture); committed(ROOT / source_capture)
        if source['signal_date'] != day or source['phase'] != signal['phase']:
            raise ValueError('Only same-day captured quotes may be reused')
        checked(source['sources_file'],source['sources_sha256']); committed(ROOT / source['sources_file'])
    directory,public,contract_path = observation_paths(day)
    if directory.exists() or public.exists():
        raise FileExistsError('Observation date already reserved')
    context = read(context_protocol)
    context_public = ROOT / context['report_directory']
    inputs = [context_protocol,str((context_public / 'summary.json').relative_to(ROOT)),
              str((context_public / 'context_audit.json').relative_to(ROOT)),audit['current_universe']]
    if source_capture:
        inputs.extend([source_capture,source['sources_file']])
    if factor_profile:
        inputs.append(factor_profile)
    contract = dict(phase='v81-date-bound-original-candidate-quote-observation',profile=profile_path,
                    profile_sha256=sha(ROOT / profile_path),day=day,prepared_at=datetime.now(timezone.utc).isoformat(),
                    context_protocol=context_protocol,source_capture=source_capture,factor_profile=factor_profile,
                    maximum_http_requests=maximum_http_requests,requested=len(symbols),
                    frozen_sha256={p:sha(ROOT / p) for p in inputs})
    contract_path.parent.mkdir(parents=True,exist_ok=True)
    write_json(contract_path,contract)
    return contract_path


def collect_originals(symbols,cache,directory,day,maximum_http_requests,factor_profile=None,client_factory=ASRDataClient):
    """A changed current stock pool cannot remove any original signal identity."""
    client,records,used,failures = None,[],0,0
    for symbol in symbols:
        if symbol in cache:
            row = dict(cache[symbol],source_mode='SAME_DATE_CAPTURE_CACHE')
        elif failures >= 3:
            row = dict(symbol=symbol,ok=False,reason='NOT_ATTEMPTED_AFTER_THREE_FAILURES')
        elif maximum_http_requests-used < 7:
            row = dict(symbol=symbol,ok=False,reason='NO_RESERVED_REQUEST_BUDGET')
        else:
            if client is None:
                client = client_factory(directory / 'live',factor_profile)
            row = client.fetch(symbol,'2025-01-01',day)
            row['source_mode'] = 'ASRDataClient'
            used += (len(list((directory / 'live/vendor' / symbol).glob('*/http/*/request.json')))
                     +len(list((directory / 'live/factors' / symbol).glob('http/*/request.json'))))
            failures = 0 if row['ok'] else failures+1
        if row['symbol'] != symbol:
            raise ValueError('Wrong observation identity')
        if row['ok']:
            bars = pd.read_parquet(checked(row['bars'],row['bars_sha256']))
            if bars.empty or bars.date.duplicated().any() or not bars.date.is_monotonic_increasing or bars.date.max() > day:
                raise ValueError('Invalid/future source dates')
        records.append(row)
    actual = len(list(directory.rglob('http/*/request.json')))
    if actual != used or used > maximum_http_requests:
        raise ValueError('Observation request accounting mismatch')
    return records,actual


def observe(contract_path):
    committed(ROOT / contract_path)
    contract = read(contract_path); day = contract['day']
    directory,public,canonical = observation_paths(day)
    if (ROOT / contract_path).resolve() != canonical.resolve():
        raise ValueError('Noncanonical dated observation contract')
    current_session(day,datetime.now(timezone.utc)); current_session(day,stamp(contract['prepared_at']))
    profile = load_profile(contract['profile'])
    checked(contract['profile'],contract['profile_sha256'])
    for path,digest in contract['frozen_sha256'].items():
        checked(path,digest)
    signal,_,symbols = signal_inputs(profile)
    if contract['phase'] != 'v81-date-bound-original-candidate-quote-observation' or contract['requested'] != len(symbols):
        raise ValueError('Changed observation contract identity/denominator')
    benchmark,audit,bench,evidence = bound_context(contract)
    calendar_extension(signal['benchmark_sessions'],benchmark.date.tolist())
    cache = cache_sources(contract,signal)
    directory.mkdir(parents=True,exist_ok=False); public.mkdir(parents=True,exist_ok=False)
    records,requests = collect_originals(symbols,cache,directory,day,contract['maximum_http_requests'],contract['factor_profile'])
    current_session(day,datetime.now(timezone.utc))
    write_json(public / 'sources.json',records)
    evidence.update({str(p.relative_to(ROOT)):sha(p) for p in directory.rglob('*') if p.is_file()})
    evidence.update({r['bars']:r['bars_sha256'] for r in records if r['ok']})
    output = dict(phase='v81-original-candidate-quote-observation',day=day,observed_at=datetime.now(timezone.utc).isoformat(),
                  contract=contract_path,contract_sha256=sha(ROOT / contract_path),profile=contract['profile'],profile_sha256=contract['profile_sha256'],
                  signal=profile['signal'],signal_sha256=sha(ROOT / profile['signal']),requested_symbols=symbols,
                  sources_file=str((public / 'sources.json').relative_to(ROOT)),sources_sha256=sha(public / 'sources.json'),
                  requested=len(symbols),known_sources=sum(r['ok'] for r in records),unknown_sources=sum(not r['ok'] for r in records),
                  benchmark=bench,sessions=benchmark.date.tolist(),evidence_sha256=evidence,
                  current_universe=audit['current_universe'],current_universe_sha256=audit['current_universe_sha256'],
                  new_http_requests=requests,qualified_win_rate=None,new_account_replays=0)
    write_json(public / 'observation.json',output)
    return public / 'observation.json'


def quote_target(signal,sessions,bars,observed_at,horizon,risk_states):
    window = target_window(signal['signal_date'],sessions,horizon)
    observed = stamp(observed_at)
    if sessions[-1] > observed.astimezone(LOCAL).date().isoformat() or stamp(signal['generated_at']) > observed:
        raise ValueError('Future sessions or signal beyond observation')
    if bars is not None and (bars.empty or bars.date.duplicated().any() or not bars.date.is_monotonic_increasing or bars.date.max() > sessions[-1]):
        raise ValueError('Duplicate, unordered or future quote dates')
    output = dict(window,canonical_open_return=None,raw_open_return=None,
                  risk_at_entry='UNKNOWN',risk_at_exit='UNKNOWN',execution_status='UNRESOLVED_NO_EXECUTION_EVIDENCE')
    if window['status'] != 'QUOTE_WINDOW_OBSERVED':
        return output
    entry,exit_date = window['entry_date'],window['exit_date']
    entry_clock = datetime.combine(datetime.fromisoformat(entry).date(),time(9,30),tzinfo=LOCAL)
    exit_clock = datetime.combine(datetime.fromisoformat(exit_date).date(),time(9,30),tzinfo=LOCAL)
    if stamp(signal['generated_at']) >= entry_clock:
        raise ValueError('Signal generated after entry opening')
    if stamp(observed_at) < exit_clock:
        raise ValueError('Exit opening has not been observed')
    output['risk_at_entry'],output['risk_at_exit'] = [risk_states.get(d,'UNKNOWN') for d in [entry,exit_date]]
    if bars is None or not {entry,exit_date}.issubset(set(bars.date)):
        output['status'] = 'UNRESOLVED_EXACT_BAR_MISSING'; return output
    legs = bars.set_index('date').loc[[entry,exit_date]]
    if 'RISK_OBSERVED_AT_DAY_CLOSE' in (output['risk_at_entry'],output['risk_at_exit']):
        output['status'] = 'UNRESOLVED_KNOWN_RISK'; return output
    if 'isST' in legs and legs.isST.astype(str).isin(['1','1.0','True']).any():
        output['status'] = 'UNRESOLVED_KNOWN_RISK'; return output
    if legs.volume.le(0).any() or legs.volume.isna().any() or ('tradestatus' in legs and legs.tradestatus.astype(str).isin(['0','0.0']).any()):
        output['status'] = 'UNRESOLVED_KNOWN_NO_QUOTE'; return output
    if 'limit_locked' in legs and legs.limit_locked.astype(str).isin(['1','1.0','True']).any():
        output['status'] = 'UNRESOLVED_KNOWN_LOCKED_LIMIT'; return output
    prices = legs[['open','raw_open']].to_numpy(dtype=float)
    if not np.isfinite(prices).all() or (prices <= 0).any():
        output['status'] = 'UNRESOLVED_INVALID_PRICE'; return output
    with np.errstate(over='ignore',invalid='ignore',divide='ignore'):
        returns = prices[1]/prices[0]-1
    if not np.isfinite(returns).all():
        output['status'] = 'UNRESOLVED_INVALID_PRICE'; return output
    output.update(status='QUOTE_READY_EXECUTION_UNRESOLVED',canonical_open_return=float(returns[0]),raw_open_return=float(returns[1]))
    return output


def quote_metrics(rankings,targets,top_k=20):
    if set(rankings) != {'asr','ridge','asr_ranker_v58'} or top_k < 1:
        raise ValueError('All three models and a positive top count required')
    for frame in rankings.values():
        if frame.symbol.duplicated().any() or set(frame.symbol) != set(targets) or not np.isfinite(frame.score).all():
            raise ValueError('Changed original ranking denominator/scores')
    for target in targets.values():
        prices = [target['canonical_open_return'],target['raw_open_return']]
        if (prices[0] is None) != (prices[1] is None) or any(v is not None and not np.isfinite(v) for v in prices):
            raise ValueError('Invalid or unpaired quote targets')
    selected = {name:frame.symbol.head(top_k).tolist() for name,frame in rankings.items()}
    required = set().union(*(set(v) for v in selected.values()))
    ready = bool(required) and all(targets[s]['canonical_open_return'] is not None for s in required)
    result = dict(top_k=top_k,required_union_count=len(required),paired_top_k_quotes_ready=ready,models={},paired_differences={},qualified_win_rate=None)
    for name,frame in rankings.items():
        values = dict(selected_count=len(selected[name]),known_selected_targets=sum(targets[s]['canonical_open_return'] is not None for s in selected[name]),
                      mean_canonical_quote_return=None,positive_canonical_quote_fraction=None,mean_raw_quote_return=None,all_candidate_rank_ic=None)
        if ready:
            returns = np.asarray([targets[s]['canonical_open_return'] for s in selected[name]],dtype=float)
            values.update(mean_canonical_quote_return=float(returns.mean()),positive_canonical_quote_fraction=float((returns > 0).mean()),
                          mean_raw_quote_return=float(np.mean([targets[s]['raw_open_return'] for s in selected[name]])))
        all_values = pd.Series([targets[s]['canonical_open_return'] for s in frame.symbol],dtype=float)
        if all_values.notna().all() and all_values.nunique() > 1 and frame.score.nunique() > 1:
            correlation = pd.Series(frame.score.to_numpy()).corr(all_values,method='spearman')
            values['all_candidate_rank_ic'] = float(correlation) if np.isfinite(correlation) else None
        result['models'][name] = values
    for left,right in [('asr','ridge'),('asr_ranker_v58','asr'),('asr_ranker_v58','ridge')]:
        result['paired_differences'][left+'_minus_'+right] = (result['models'][left]['mean_canonical_quote_return']-
            result['models'][right]['mean_canonical_quote_return']) if ready else None
    return result


def validated_observation(path,profile_path,profile,signal,symbols):
    committed(path); observation = read(path)
    if (observation['phase'] != 'v81-original-candidate-quote-observation' or observation['profile'] != profile_path
        or observation['signal'] != profile['signal'] or observation['profile_sha256'] != sha(ROOT / profile_path)
        or observation['signal_sha256'] != sha(ROOT / profile['signal'])):
        raise ValueError('Observation belongs to different signal/profile')
    checked(observation['contract'],observation['contract_sha256']); committed(ROOT / observation['contract'])
    contract = read(observation['contract'])
    directory,public,canonical = observation_paths(observation['day'])
    if ((ROOT / observation['contract']).resolve() != canonical.resolve() or path.resolve() != (public / 'observation.json').resolve()
        or contract['phase'] != 'v81-date-bound-original-candidate-quote-observation'
        or contract['day'] != observation['day'] or contract['profile'] != profile_path
        or contract['profile_sha256'] != observation['profile_sha256'] or contract['requested'] != len(symbols)):
        raise ValueError('Observation contract date, path or identity changed')
    for name,digest in contract['frozen_sha256'].items():
        checked(name,digest)
    observed = stamp(observation['observed_at'])
    current_session(observation['day'],observed)
    if observed > datetime.now(timezone.utc) or stamp(contract['prepared_at']) > observed:
        raise ValueError('Future or backdated observation')
    current_session(observation['day'],stamp(contract['prepared_at']))
    benchmark,audit,bench,context_evidence = bound_context(contract)
    if (observation['benchmark'] != bench or observation['current_universe'] != audit['current_universe']
        or observation['current_universe_sha256'] != audit['current_universe_sha256']):
        raise ValueError('Observation calendar/universe not bound to context audit')
    if observation['sessions'] != benchmark.date.tolist() or benchmark.date.iloc[-1] != observation['day']:
        raise ValueError('Changed/stale observation calendar')
    calendar_extension(signal['benchmark_sessions'],observation['sessions'])
    if observation['requested_symbols'] != symbols or observation['requested'] != len(symbols):
        raise ValueError('Original candidate denominator changed')
    sources = read(checked(observation['sources_file'],observation['sources_sha256'])); committed(ROOT / observation['sources_file'])
    if [r['symbol'] for r in sources] != symbols:
        raise ValueError('Missing or reordered original identities')
    if (observation['known_sources'] != sum(r['ok'] for r in sources)
        or observation['unknown_sources'] != sum(not r['ok'] for r in sources)):
        raise ValueError('Changed known/unknown source counts')
    cache = cache_sources(contract,signal)
    expected_evidence = dict(context_evidence)
    expected_evidence.update({str(p.relative_to(ROOT)):sha(p) for p in directory.rglob('*') if p.is_file()})
    used,failures = 0,0
    for row in sources:
        symbol = row['symbol']
        if symbol in cache:
            if row != dict(cache[symbol],source_mode='SAME_DATE_CAPTURE_CACHE'):
                raise ValueError('Observation source differs from sealed same-date cache')
        elif row.get('source_mode') == 'ASRDataClient':
            if failures >= 3 or contract['maximum_http_requests']-used < 7:
                raise ValueError('Live source attempted outside reserved budget/circuit')
            saved = read(directory / 'live/canonical' / symbol / 'result.json')
            if row != dict(saved,source_mode='ASRDataClient'):
                raise ValueError('Observation source differs from live result receipt')
            calls = (len(list((directory / 'live/vendor' / symbol).glob('*/http/*/request.json')))
                     +len(list((directory / 'live/factors' / symbol).glob('http/*/request.json'))))
            if calls > 7:
                raise ValueError('Live per-symbol request reservation exceeded')
            used += calls; failures = 0 if row['ok'] else failures+1
        else:
            reason = 'NOT_ATTEMPTED_AFTER_THREE_FAILURES' if failures >= 3 else 'NO_RESERVED_REQUEST_BUDGET'
            if row != dict(symbol=symbol,ok=False,reason=reason) or (failures < 3 and contract['maximum_http_requests']-used >= 7):
                raise ValueError('Unexplained missing original source')
        if row['ok']:
            checked(row['bars'],row['bars_sha256'])
            expected_evidence[row['bars']] = row['bars_sha256']
    actual = len(list(directory.rglob('http/*/request.json')))
    if actual != used or used != observation['new_http_requests'] or used > contract['maximum_http_requests']:
        raise ValueError('Observation request accounting mismatch')
    if observation['evidence_sha256'] != expected_evidence:
        raise ValueError('Incomplete or changed raw observation evidence manifest')
    for name,digest in observation['evidence_sha256'].items():
        checked(name,digest)
    return observation,{r['symbol']:r for r in sources}


def risk_vintage(observations,observed_at):
    states = {}
    for _,previous,_ in observations:
        if stamp(previous['observed_at']) > stamp(observed_at):
            continue
        states[previous['day']] = {r['symbol']:('RISK_OBSERVED_AT_DAY_CLOSE' if r['provider_risk_member'] or r['reason'] in
            ['RISK_OR_EXIT_NAME','PROVIDER_RISK_BOARD'] else 'DAY_CLOSE_NAME_RISK_SCREEN_ONLY') for r in read(previous['current_universe'])}
    return states


def evaluate(profile_path):
    profile = load_profile(profile_path)
    signal,rankings,symbols = signal_inputs(profile)
    root = ROOT / 'reports_v3/asr_v81/observations'
    if (any(not (p / 'observation.json').exists() for p in root.glob('*') if p.is_dir())
        or any(not (root / p.name / 'observation.json').exists() for p in (ROOT / 'data_research/asr_v81/observations').glob('*') if p.is_dir())):
        raise ValueError('Unfinished observation directory must be investigated')
    paths = sorted(root.glob('*/observation.json'))
    if not paths:
        raise ValueError('No committed quote observations')
    observations = [(p,*validated_observation(p,profile_path,profile,signal,symbols)) for p in paths]
    observations.sort(key=lambda r:(stamp(r[1]['observed_at']),sha(r[0])))
    for left,right in zip(observations,observations[1:]):
        calendar_extension(left[1]['sessions'],right[1]['sessions'])
    key = hashlib.sha256(json.dumps(dict(profile=sha(ROOT / profile_path),signal=sha(ROOT / profile['signal']),
        observations={str(p.relative_to(ROOT)):sha(p) for p,_,_ in observations}),sort_keys=True).encode()).hexdigest()
    public = ROOT / 'reports_v3/asr_v81/evaluations' / key
    public.mkdir(parents=True,exist_ok=False)
    results = []
    for path,observation,sources in observations:
        risk_by_day = risk_vintage(observations,observation['observed_at'])
        targets = {h:{} for h in [1,3,5]}
        mature = any(target_window(signal['signal_date'],observation['sessions'],h)['status'] == 'QUOTE_WINDOW_OBSERVED' for h in [1,3,5])
        for symbol in symbols:
            row = sources[symbol]
            bars = pd.read_parquet(ROOT / row['bars']) if mature and row['ok'] else None
            if bars is not None and (bars.date.max() > observation['day'] or not bars.date.is_monotonic_increasing):
                raise ValueError('Source bars beyond observation date or out of order')
            risk = {day:states.get(symbol,'UNKNOWN_NOT_IN_RETURNED_LIST') for day,states in risk_by_day.items()}
            for horizon in [1,3,5]:
                targets[horizon][symbol] = quote_target(signal,observation['sessions'],bars,observation['observed_at'],horizon,risk)
        for horizon in [1,3,5]:
            file = public / (observation['day']+'_h'+str(horizon)+'_targets.json')
            write_json(file,targets[horizon])
            results.append(dict(observation=str(path.relative_to(ROOT)),observation_sha256=sha(path),asof=observation['day'],horizon=horizon,
                window=target_window(signal['signal_date'],observation['sessions'],horizon),
                targets_file=str(file.relative_to(ROOT)),targets_sha256=sha(file),candidates=len(symbols),
                ready_targets=sum(r['canonical_open_return'] is not None for r in targets[horizon].values()),
                metrics=quote_metrics(rankings,targets[horizon],20)))
    output = dict(phase='v81-three-model-exact-horizon-quote-evaluation',generated_at=datetime.now(timezone.utc).isoformat(),
                  profile=profile_path,profile_sha256=sha(ROOT / profile_path),signal=profile['signal'],signal_sha256=sha(ROOT / profile['signal']),
                  observations={str(p.relative_to(ROOT)):sha(p) for p,_,_ in observations},results=results,
                  signal_days=1,observation_vintages=len(observations),primary_horizon=5,secondary_horizons=[1,3],
                  independent_cohort_samples_not_equal_to_vintages=True,new_http_requests=0,new_training_runs=0,new_account_replays=0,
                  model_promoted=False,qualified_win_rate=None,whole_history_net_metrics=None)
    write_json(public / 'evaluation.json',output)
    return public / 'evaluation.json'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action',required=True)
    p = commands.add_parser('prepare'); p.add_argument('profile'); p.add_argument('--day',required=True)
    p.add_argument('--context-protocol',required=True); p.add_argument('--source-capture'); p.add_argument('--factor-profile')
    p.add_argument('--maximum-http-requests',type=int,default=0)
    commands.add_parser('observe').add_argument('contract')
    commands.add_parser('evaluate').add_argument('profile')
    args = parser.parse_args()
    if args.action == 'prepare':
        result = prepare(args.profile,args.day,args.context_protocol,args.source_capture,args.factor_profile,args.maximum_http_requests)
    elif args.action == 'observe':
        result = observe(args.contract)
    else:
        result = evaluate(args.profile)
    print(str(result.relative_to(ROOT)))
