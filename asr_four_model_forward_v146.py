"""Prospective four-model capture with three raw-price sources and bounded requests."""
import argparse
import json
from unittest.mock import patch

import pandas as pd

import asr_four_model_forward_v141 as previous
import asr_four_model_forward_v125 as suspension
from asr_market_data_v145 import ASRDataClient, PROVIDERS

frozen = previous.frozen
BASE_LOAD_PROFILE = frozen.load_profile
REGISTRY = 'research/asr_v146_three_source_forward.json'
MAXIMUM_PER_SYMBOL = 8  # Eastmoney 2, Tencent 1, Sina 5, or a separate factor when earlier raw succeeds.


def paths(day):
    if frozen.datetime.fromisoformat(day).date().isoformat() != day:
        raise ValueError('Noncanonical cohort date')
    return (frozen.ROOT/'data_research/asr_v146/cohorts'/day,
        frozen.ROOT/'reports_v3/asr_v146/cohorts'/day,
        frozen.ROOT/'research/asr_daily_contracts'/day/'four_model_forward_v146.json')


def registry():
    path = frozen.ROOT/REGISTRY
    frozen.committed(path)
    spec = frozen.read(REGISTRY)
    if spec['providers'] != list(PROVIDERS):
        raise ValueError('Unregistered provider order')
    for name, digest in spec['frozen_sha256'].items():
        frozen.checked(name, digest)
        frozen.committed(frozen.ROOT / name)
    return spec


def prepare(day, context_protocol, suspension_review, maximum_http_requests):
    rules = registry()
    with patch.object(frozen, 'paths', paths):
        contract = previous.prepare(day, context_protocol, suspension_review, maximum_http_requests)
    spec = json.loads(contract.read_bytes())
    if frozen.stamp(rules['registered_at']) > frozen.stamp(spec['registered_at']):
        raise ValueError('Capture predates three-source registration')
    spec.update(raw_source_adapter=REGISTRY, raw_source_adapter_sha256=frozen.sha(frozen.ROOT/REGISTRY),
                raw_provider_order=list(PROVIDERS), maximum_per_symbol=MAXIMUM_PER_SYMBOL)
    spec['frozen_sha256'].update(rules['frozen_sha256'])
    spec['frozen_sha256'][REGISTRY] = spec['raw_source_adapter_sha256']
    contract.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + '\n')
    return contract


def load_profile(protocol):
    rules = registry()
    with patch.object(frozen, 'paths', paths), patch.object(frozen, 'load_profile', BASE_LOAD_PROFILE):
        spec, models = previous.load_profile(protocol)
    if (spec.get('raw_source_adapter') != REGISTRY
        or spec.get('raw_source_adapter_sha256') != frozen.sha(frozen.ROOT/REGISTRY)
        or spec.get('raw_provider_order') != list(PROVIDERS)
        or spec.get('maximum_per_symbol') != MAXIMUM_PER_SYMBOL
        or frozen.stamp(spec['registered_at']) < frozen.stamp(rules['registered_at'])
        or not set(rules['frozen_sha256']).issubset(spec['frozen_sha256'])):
        raise ValueError('Unbound three-source capture')
    return spec, models


def collect_originals(symbols, cache, directory, day, maximum_http_requests,
                      factor_profile=None, required_by_symbol=None):
    required = required_by_symbol or {}
    if cache or factor_profile or not set(required).issubset(symbols):
        raise ValueError('Three-source capture requires the registered original pool')
    if any(len(dates) != 1 or dates[0] >= day for dates in required.values()):
        raise ValueError('Invalid pre-suspension coverage')
    live = directory/'live'
    client = ASRDataClient(live, required_sessions=[day], minimum_rows=1)
    records, used, failures = [], 0, 0
    for symbol in symbols:
        if failures >= 3:
            row = dict(symbol=symbol, ok=False, reason='NOT_ATTEMPTED_AFTER_THREE_FAILURES')
        elif maximum_http_requests-used < MAXIMUM_PER_SYMBOL:
            row = dict(symbol=symbol, ok=False, reason='NO_RESERVED_REQUEST_BUDGET')
        else:
            client.router.required_sessions = tuple(required.get(symbol, [day]))
            row = client.fetch(symbol, '2025-01-01', day)
            if row['symbol'] != symbol:
                raise ValueError('Unexpected source identity')
            row['source_mode'] = 'ASRDataClient'
            if row['ok']:
                bars = pd.read_parquet(frozen.checked(row['bars'], row['bars_sha256']))
                if bars.empty or bars.date.duplicated().any() or not bars.date.is_monotonic_increasing or bars.date.max() > day:
                    raise ValueError('Invalid source dates')
                if symbol in required and bars.date.gt(required[symbol][0]).any():
                    row.update(ok=False, reason='PRIMARY_SUSPENSION_CONFLICTS_WITH_SIGNAL_DAY_BAR')
            used += sum(len(list(p.glob('**/http/*/request.json'))) for p in
                        (live/'vendor'/symbol, live/'factors'/symbol))
            failures = 0 if row['ok'] else failures + 1
        records.append(row)
    if len(list(live.rglob('http/*/request.json'))) != used or used > maximum_http_requests:
        raise ValueError('Source request accounting mismatch')
    return records, used


def run(protocol):
    load_profile(protocol)
    with patch.object(frozen, 'paths', paths), patch.object(suspension, 'collect_originals', collect_originals):
        return previous.run(protocol)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    p = commands.add_parser('prepare')
    p.add_argument('--day', required=True)
    p.add_argument('--context-protocol', required=True)
    p.add_argument('--suspension-review', required=True)
    p.add_argument('--maximum-http-requests', type=int, required=True)
    commands.add_parser('run').add_argument('protocol')
    args = parser.parse_args()
    if args.action == 'prepare':
        result = prepare(args.day,args.context_protocol,args.suspension_review,args.maximum_http_requests)
    else:
        result = run(args.protocol)
    print(result.relative_to(frozen.ROOT))
