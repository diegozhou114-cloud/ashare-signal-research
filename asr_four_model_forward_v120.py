"""Prospective v86-compatible four-model signals with v111 coverage failover."""
import argparse
from datetime import datetime, timezone
from unittest.mock import patch

import asr_four_model_forward_v86 as frozen
from asr_forward_collect_v120 import collect_originals

REGISTRY = 'research/asr_v120_forward_failover.json'
EARLIEST_DAY = '2026-11-19'


def registry():
    frozen.committed(frozen.ROOT / REGISTRY)
    rules = frozen.read(REGISTRY)
    for name, digest in rules['frozen_sha256'].items():
        frozen.checked(name,digest); frozen.committed(frozen.ROOT / name)
    return rules


def load_profile(protocol):
    spec, models = frozen.load_profile(protocol)
    rules = registry()
    if (spec.get('capture_adapter') != REGISTRY or spec.get('capture_adapter_sha256') != frozen.sha(frozen.ROOT / REGISTRY)
        or spec['day'] < EARLIEST_DAY or spec.get('canonical_cache') or spec.get('factor_profile')
        or spec.get('required_sessions') != [spec['day']] or spec.get('source_minimum_rows') != 1
        or frozen.stamp(spec['registered_at']) < frozen.stamp(rules['registered_at'])
        or not set(rules['frozen_sha256']).issubset(spec['frozen_sha256'])):
        raise ValueError('Missing or changed session-aware prospective capture binding')
    return spec, models


def prepare(day, context_protocol, maximum_http_requests=0):
    now = datetime.now(timezone.utc); frozen.current_session(day,now)
    rules, models = registry(),frozen.load_registry()
    if day < EARLIEST_DAY or frozen.stamp(rules['registered_at']) > now:
        raise ValueError('Session-aware adapter cannot backdate a signal')
    eligible,_,audit = frozen.current_context(dict(day=day,context_protocol=context_protocol))
    if type(maximum_http_requests) is not int or not 0 <= maximum_http_requests <= 7 * len(eligible):
        raise ValueError('Invalid live request budget')
    directory,public,contract = frozen.paths(day)
    if directory.exists() or public.exists() or contract.exists(): raise FileExistsError('Cohort already reserved')
    context = frozen.read(context_protocol)
    files = [frozen.REGISTRY,REGISTRY,context_protocol,context['report_directory'] + '/summary.json',
             context['report_directory'] + '/context_audit.json',audit['current_universe']]
    spec = dict(phase='v86-dated-four-model-forward-protocol',day=day,registered_at=now.isoformat(),
        registry=frozen.REGISTRY,registry_sha256=frozen.sha(frozen.ROOT / frozen.REGISTRY),context_protocol=context_protocol,
        data_directory=str(directory.relative_to(frozen.ROOT)),report_directory=str(public.relative_to(frozen.ROOT)),
        signal=str((public / 'signal.json').relative_to(frozen.ROOT)),maximum_http_requests=maximum_http_requests,
        factor_profile=None,history_start='2025-01-01',models=models['models'],capture_adapter=REGISTRY,
        capture_adapter_sha256=frozen.sha(frozen.ROOT / REGISTRY),required_sessions=[day],source_minimum_rows=1,
        frozen_sha256={**rules['frozen_sha256'],**{p:frozen.sha(frozen.ROOT / p) for p in files}})
    contract.parent.mkdir(parents=True,exist_ok=True); frozen.write_json(contract,spec)
    return contract


def run(protocol):
    load_profile(protocol)
    # All feature, score, clock, complete-pool and serialization logic is frozen.
    # The temporary binding is local to this command and restored on any error.
    with patch.object(frozen,'collect_originals',collect_originals): return frozen.run(protocol)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action',required=True)
    p = commands.add_parser('prepare'); p.add_argument('--day',required=True); p.add_argument('--context-protocol',required=True)
    p.add_argument('--maximum-http-requests',type=int,default=0)
    commands.add_parser('run').add_argument('protocol')
    args = parser.parse_args()
    result = prepare(args.day,args.context_protocol,args.maximum_http_requests) if args.action == 'prepare' else run(args.protocol)
    print(result.relative_to(frozen.ROOT))
