"""Dated observation adapter for v86, isolated by signal date and observation date.

The four acquisition/validation workflows retain the v81 evidence checks verbatim
apart from four-model identity, phase and cohort namespace. Pure quote clocks,
source collection, risk vintages and context validators are imported unchanged.
No mutable globals or runtime monkeypatches are used.
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

import asr_four_model_forward_v86 as forward
from asr_forward_akshare_v80 import (ROOT, checked, committed, current_context,
    read, sha, target_window, write_json)
from asr_forward_v53 import current_session
from asr_quote_eval_v81 import (bound_context, cache_sources, calendar_extension,
    collect_originals, quote_target, risk_vintage, stamp)
from asr_four_model_forward_v86 import quote_metrics


def load_profile(path):
    profile, _ = forward.load_profile(path)
    return dict(profile, _protocol=path)


def signal_inputs(profile):
    return forward.signal_inputs(profile['_protocol'])


def observation_paths(profile, day):
    if datetime.fromisoformat(day).date().isoformat() != day or day < profile['day']:
        raise ValueError('Invalid observation/cohort date')
    return (ROOT / profile['data_directory'] / 'observations' / day,
            ROOT / profile['report_directory'] / 'observations' / day,
            ROOT / 'research/asr_daily_contracts' / day /
            ('four_model_observation_v86__' + profile['day'] + '.json'))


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
    directory,public,contract_path = observation_paths(profile,day)
    if directory.exists() or public.exists() or contract_path.exists():
        raise FileExistsError('Observation date already reserved')
    context = read(context_protocol)
    context_public = ROOT / context['report_directory']
    inputs = [context_protocol,str((context_public / 'summary.json').relative_to(ROOT)),
              str((context_public / 'context_audit.json').relative_to(ROOT)),audit['current_universe']]
    if source_capture:
        inputs.extend([source_capture,source['sources_file']])
    if factor_profile:
        inputs.append(factor_profile)
    contract = dict(phase='v86-date-bound-four-model-quote-observation',profile=profile_path,
                    profile_sha256=sha(ROOT / profile_path),day=day,prepared_at=datetime.now(timezone.utc).isoformat(),
                    context_protocol=context_protocol,source_capture=source_capture,factor_profile=factor_profile,
                    maximum_http_requests=maximum_http_requests,requested=len(symbols),
                    frozen_sha256={p:sha(ROOT / p) for p in inputs})
    contract_path.parent.mkdir(parents=True,exist_ok=True)
    write_json(contract_path,contract)
    return contract_path


def observe(contract_path):
    committed(ROOT / contract_path)
    contract = read(contract_path); day = contract['day']
    profile = load_profile(contract['profile'])
    directory,public,canonical = observation_paths(profile,day)
    if (ROOT / contract_path).resolve() != canonical.resolve():
        raise ValueError('Noncanonical dated observation contract')
    current_session(day,datetime.now(timezone.utc)); current_session(day,stamp(contract['prepared_at']))
    checked(contract['profile'],contract['profile_sha256'])
    for path,digest in contract['frozen_sha256'].items():
        checked(path,digest)
    signal,_,symbols = signal_inputs(profile)
    if contract['phase'] != 'v86-date-bound-four-model-quote-observation' or contract['requested'] != len(symbols):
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
    output = dict(phase='v86-four-model-quote-observation',day=day,observed_at=datetime.now(timezone.utc).isoformat(),
                  contract=contract_path,contract_sha256=sha(ROOT / contract_path),profile=contract['profile'],profile_sha256=contract['profile_sha256'],
                  signal=profile['signal'],signal_sha256=sha(ROOT / profile['signal']),requested_symbols=symbols,
                  sources_file=str((public / 'sources.json').relative_to(ROOT)),sources_sha256=sha(public / 'sources.json'),
                  requested=len(symbols),known_sources=sum(r['ok'] for r in records),unknown_sources=sum(not r['ok'] for r in records),
                  benchmark=bench,sessions=benchmark.date.tolist(),evidence_sha256=evidence,
                  current_universe=audit['current_universe'],current_universe_sha256=audit['current_universe_sha256'],
                  new_http_requests=requests,qualified_win_rate=None,new_account_replays=0)
    write_json(public / 'observation.json',output)
    return public / 'observation.json'


def validated_observation(path,profile_path,profile,signal,symbols):
    committed(path); observation = read(path)
    if (observation['phase'] != 'v86-four-model-quote-observation' or observation['profile'] != profile_path
        or observation['signal'] != profile['signal'] or observation['profile_sha256'] != sha(ROOT / profile_path)
        or observation['signal_sha256'] != sha(ROOT / profile['signal'])):
        raise ValueError('Observation belongs to different signal/profile')
    checked(observation['contract'],observation['contract_sha256']); committed(ROOT / observation['contract'])
    contract = read(observation['contract'])
    directory,public,canonical = observation_paths(profile,observation['day'])
    if ((ROOT / observation['contract']).resolve() != canonical.resolve() or path.resolve() != (public / 'observation.json').resolve()
        or contract['phase'] != 'v86-date-bound-four-model-quote-observation'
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


def evaluate(profile_path):
    profile = load_profile(profile_path)
    signal,rankings,symbols = signal_inputs(profile)
    root = ROOT / profile['report_directory'] / 'observations'
    if (any(not (p / 'observation.json').exists() for p in root.glob('*') if p.is_dir())
        or any(not (root / p.name / 'observation.json').exists() for p in (ROOT / profile['data_directory'] / 'observations').glob('*') if p.is_dir())):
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
    public = ROOT / profile['report_directory'] / 'evaluations' / key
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
    output = dict(phase='v86-four-model-exact-horizon-quote-evaluation',generated_at=datetime.now(timezone.utc).isoformat(),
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
    print(result.relative_to(ROOT))
