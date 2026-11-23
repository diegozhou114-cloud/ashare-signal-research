"""Collect quote observations with the three-source raw router."""
import argparse
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd

import asr_four_model_gate_v147 as gate
import asr_four_model_observation_v86 as legacy
from asr_four_model_forward_v146 import MAXIMUM_PER_SYMBOL
from asr_market_data_v145 import ASRDataClient, PROVIDERS

ROOT = legacy.ROOT
REGISTRY = 'research/asr_v164_quote_observation_sources.json'
read, sha, committed, checked = legacy.read, legacy.sha, legacy.committed, legacy.checked
BASE_VALIDATE = legacy.validated_observation


def registry():
    committed(ROOT / REGISTRY)
    result = read(REGISTRY)
    if result['providers'] != list(PROVIDERS) or result['maximum_per_symbol'] != MAXIMUM_PER_SYMBOL:
        raise ValueError('Changed three-source observation contract')
    for name,digest in result['frozen_sha256'].items():
        checked(name,digest)
        committed(ROOT / name)
    return result


def prepare(protocol, day, context_protocol, source_capture=None, maximum_http_requests=0):
    moment = datetime.now(timezone.utc)
    legacy.current_session(day,moment)
    rules = registry()
    if legacy.stamp(rules['registered_at']) > moment:
        raise ValueError('Observation precedes source registration')
    gate.validated_audit(protocol)
    with gate.scope_for(protocol):
        profile = legacy.load_profile(protocol)
        signal,_,symbols = legacy.signal_inputs(profile)
    if type(maximum_http_requests) is not int or not 0 <= maximum_http_requests <= MAXIMUM_PER_SYMBOL*len(symbols):
        raise ValueError('Invalid observation HTTP budget')
    _,benchmark,audit = legacy.current_context(dict(day=day,context_protocol=context_protocol))
    legacy.calendar_extension(signal['benchmark_sessions'],benchmark.date.tolist())
    context = read(context_protocol)
    base = context['report_directory']
    inputs = [context_protocol, base+'/summary.json', base+'/context_audit.json', audit['current_universe'], REGISTRY]
    if source_capture:
        source = read(source_capture)
        other_protocol = source['protocol']
        source_audit = gate.validated_audit(other_protocol)
        if (source_audit['signal'] != source_capture or source_audit['signal_sha256'] != sha(ROOT/source_capture)
            or source['signal_date'] != day or source['phase'] != signal['phase'] or not source['source_complete']):
            raise ValueError('Expected a complete, independently audited same-day source capture')
        committed(ROOT / source_capture)
        committed(ROOT / source['sources_file'])
        checked(source['sources_file'],source['sources_sha256'])
        inputs.extend((source_capture,source['sources_file']))
    data,public,path = legacy.observation_paths(profile,day)
    if data.exists() or public.exists() or path.exists():
        raise FileExistsError('Observation date already reserved')
    contract = dict(phase='v86-date-bound-four-model-quote-observation',profile=protocol,
        profile_sha256=sha(ROOT/protocol),day=day,prepared_at=moment.isoformat(),context_protocol=context_protocol,
        source_capture=source_capture,factor_profile=None,maximum_http_requests=maximum_http_requests,requested=len(symbols),
        source_adapter=REGISTRY,raw_provider_order=list(PROVIDERS),maximum_per_symbol=MAXIMUM_PER_SYMBOL,
        frozen_sha256={**rules['frozen_sha256'],**{p:sha(ROOT/p) for p in inputs}})
    path.parent.mkdir(parents=True,exist_ok=True)
    legacy.write_json(path,contract)
    return path


def validate_contract(contract):
    rules = registry()
    if (contract['source_adapter'] != REGISTRY or contract['raw_provider_order'] != list(PROVIDERS)
        or contract['maximum_per_symbol'] != MAXIMUM_PER_SYMBOL or contract['factor_profile'] is not None
        or contract['frozen_sha256'].get(REGISTRY) != sha(ROOT/REGISTRY)
        or type(contract['maximum_http_requests']) is not int
        or not 0 <= contract['maximum_http_requests'] <= MAXIMUM_PER_SYMBOL*contract['requested']
        or legacy.stamp(contract['prepared_at']) < legacy.stamp(rules['registered_at'])
        or any(contract['frozen_sha256'].get(n) != h for n,h in rules['frozen_sha256'].items())):
        raise ValueError('Missing or changed registered three-source observation inputs')


def request_count(live, symbol):
    return (len(list((live/'vendor'/symbol).glob('*/http/*/request.json')))
        + len(list((live/'factors'/symbol).glob('http/*/request.json'))))


def collect_originals(symbols, cache, directory, day, maximum_http_requests, factor_profile=None):
    if factor_profile:
        raise ValueError('Observation factor must be live or part of same-day audited canonical capture')
    records, used, failures = [], 0, 0
    live = directory/'live'
    client = None
    for symbol in symbols:
        if symbol in cache:
            row = dict(cache[symbol],source_mode='SAME_DATE_CAPTURE_CACHE')
        elif failures >= 3:
            row = dict(symbol=symbol,ok=False,reason='NOT_ATTEMPTED_AFTER_THREE_FAILURES')
        elif maximum_http_requests-used < MAXIMUM_PER_SYMBOL:
            row = dict(symbol=symbol,ok=False,reason='NO_RESERVED_REQUEST_BUDGET')
        else:
            if client is None:
                client=ASRDataClient(live,required_sessions=[day],minimum_rows=1)
            row = client.fetch(symbol,'2025-01-01',day)
            count = request_count(live,symbol)
            if count > MAXIMUM_PER_SYMBOL:
                raise ValueError('Per-stock request reservation exceeded')
            used += count
            failures = 0 if row['ok'] else failures+1
            row['source_mode'] = 'ASRDataClient'
        if row['symbol'] != symbol:
            raise ValueError('Wrong source identity')
        if row['ok'] and row['source_mode']=='ASRDataClient':
            table = pd.read_parquet(checked(row['bars'],row['bars_sha256']))
            if table.empty or not table.date.is_unique or not table.date.is_monotonic_increasing or table.date.iloc[-1]!=day:
                raise ValueError('No exact latest-day coverage in selected live source')
        records.append(row)
    if len(list(live.rglob('http/*/request.json'))) != used or used > maximum_http_requests:
        raise ValueError('Observation request accounting mismatch')
    return records,used


def observe(contract_path):
    contract = read(contract_path)
    if 'source_adapter' not in contract:
        return gate.observe(contract_path)
    validate_contract(contract)
    gate.validated_audit(contract['profile'])
    with gate.scope_for(contract['profile']), patch.object(legacy,'collect_originals',collect_originals):
        return legacy.observe(contract_path)


def validated_observation(path,profile_path,profile,signal,symbols):
    committed(path); observation = read(path)
    if (observation['phase'] != 'v86-four-model-quote-observation' or observation['profile'] != profile_path
        or observation['signal'] != profile['signal'] or observation['profile_sha256'] != sha(ROOT / profile_path)
        or observation['signal_sha256'] != sha(ROOT / profile['signal'])):
        raise ValueError('Observation belongs to different signal/profile')
    checked(observation['contract'],observation['contract_sha256']); committed(ROOT / observation['contract'])
    contract = read(observation['contract'])
    if 'source_adapter' not in contract:
        return BASE_VALIDATE(path,profile_path,profile,signal,symbols)
    validate_contract(contract)
    directory,public,canonical = legacy.observation_paths(profile,observation['day'])
    if ((ROOT / observation['contract']).resolve() != canonical.resolve() or path.resolve() != (public / 'observation.json').resolve()
        or contract['phase'] != 'v86-date-bound-four-model-quote-observation'
        or contract['day'] != observation['day'] or contract['profile'] != profile_path
        or contract['profile_sha256'] != observation['profile_sha256'] or contract['requested'] != len(symbols)):
        raise ValueError('Observation contract date, path or identity changed')
    for name,digest in contract['frozen_sha256'].items():
        checked(name,digest)
    observed = legacy.stamp(observation['observed_at'])
    legacy.current_session(observation['day'],observed)
    if observed > datetime.now(timezone.utc) or legacy.stamp(contract['prepared_at']) > observed:
        raise ValueError('Future or backdated observation')
    legacy.current_session(observation['day'],legacy.stamp(contract['prepared_at']))
    benchmark,audit,bench,context_evidence = legacy.bound_context(contract)
    if (observation['benchmark'] != bench or observation['current_universe'] != audit['current_universe']
        or observation['current_universe_sha256'] != audit['current_universe_sha256']):
        raise ValueError('Observation calendar/universe not bound to context audit')
    if observation['sessions'] != benchmark.date.tolist() or benchmark.date.iloc[-1] != observation['day']:
        raise ValueError('Changed/stale observation calendar')
    legacy.calendar_extension(signal['benchmark_sessions'],observation['sessions'])
    if observation['requested_symbols'] != symbols or observation['requested'] != len(symbols):
        raise ValueError('Original candidate denominator changed')
    sources = read(checked(observation['sources_file'],observation['sources_sha256'])); committed(ROOT / observation['sources_file'])
    if [r['symbol'] for r in sources] != symbols:
        raise ValueError('Missing or reordered original identities')
    if (observation['known_sources'] != sum(r['ok'] for r in sources)
        or observation['unknown_sources'] != sum(not r['ok'] for r in sources)):
        raise ValueError('Changed known/unknown source counts')
    cache = legacy.cache_sources(contract,signal)
    expected_evidence = dict(context_evidence)
    expected_evidence.update({str(p.relative_to(ROOT)):sha(p) for p in directory.rglob('*') if p.is_file()})
    used,failures = 0,0
    for row in sources:
        symbol = row['symbol']
        if symbol in cache:
            if row != dict(cache[symbol],source_mode='SAME_DATE_CAPTURE_CACHE'):
                raise ValueError('Observation source differs from sealed same-date cache')
        elif row.get('source_mode') == 'ASRDataClient':
            if failures >= 3 or contract['maximum_http_requests']-used < MAXIMUM_PER_SYMBOL:
                raise ValueError('Live source attempted outside reserved budget/circuit')
            saved = read(directory / 'live/canonical' / symbol / 'result.json')
            if row != dict(saved,source_mode='ASRDataClient'):
                raise ValueError('Observation source differs from live result receipt')
            calls = request_count(directory/'live',symbol)
            if row['ok']:
                route = read(directory/'live/vendor'/symbol/'route.json')
                bars = pd.read_parquet(checked(row['bars'],row['bars_sha256']))
                if (bars.empty or not bars.date.is_unique or not bars.date.is_monotonic_increasing
                    or route['required_sessions'] != [observation['day']] or not route['ok']
                    or route['selected_provider'] != row['raw_provider'] or bars.date.iloc[-1] != observation['day']):
                    raise ValueError('Changed live observation time or raw route')
            if calls > MAXIMUM_PER_SYMBOL:
                raise ValueError('Live per-symbol request reservation exceeded')
            used += calls; failures = 0 if row['ok'] else failures+1
        else:
            reason = 'NOT_ATTEMPTED_AFTER_THREE_FAILURES' if failures >= 3 else 'NO_RESERVED_REQUEST_BUDGET'
            if row != dict(symbol=symbol,ok=False,reason=reason) or (failures < 3 and contract['maximum_http_requests']-used >= MAXIMUM_PER_SYMBOL):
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

def evaluate(protocol):
    gate.validated_audit(protocol)
    with gate.scope_for(protocol), patch.object(legacy,'validated_observation',validated_observation):
        return legacy.evaluate(protocol)


def statistics(context_protocol):
    import asr_four_model_statistics_v147 as paired
    with patch.object(legacy,'validated_observation',validated_observation):
        return paired.run(context_protocol)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action',required=True)
    p=commands.add_parser('prepare')
    p.add_argument('protocol')
    p.add_argument('--day',required=True)
    p.add_argument('--context-protocol',required=True)
    p.add_argument('--source-capture')
    p.add_argument('--maximum-http-requests',type=int,default=0)
    commands.add_parser('observe').add_argument('contract')
    commands.add_parser('evaluate').add_argument('protocol')
    commands.add_parser('statistics').add_argument('context_protocol')
    args=parser.parse_args()
    if args.action=='prepare':
        result=prepare(args.protocol,args.day,args.context_protocol,args.source_capture,args.maximum_http_requests)
    elif args.action=='observe':
        result=observe(args.contract)
    elif args.action=='evaluate':
        result=evaluate(args.protocol)
    else:
        result=statistics(args.context_protocol)
    print(result.relative_to(ROOT))
