"""New dated signals with bounded, reviewed announced-suspension exclusions."""
import argparse
from datetime import datetime, timezone
from functools import partial
from unittest.mock import patch

import asr_four_model_forward_v120 as previous
from asr_forward_collect_v124 import collect_originals
from asr_suspension_policy_v124 import required_sessions

frozen = previous.frozen
REGISTRY = 'research/asr_v124_suspension_adapter.json'


def registry():
    frozen.committed(frozen.ROOT / REGISTRY); rules = frozen.read(REGISTRY)
    for name, digest in rules['frozen_sha256'].items():
        frozen.checked(name, digest); frozen.committed(frozen.ROOT / name)
    return rules


def load_profile(protocol):
    spec, models = previous.load_profile(protocol); rules = registry()
    if (spec.get('suspension_adapter') != REGISTRY
        or spec.get('suspension_adapter_sha256') != frozen.sha(frozen.ROOT / REGISTRY)
        or frozen.stamp(spec['registered_at']) < frozen.stamp(rules['registered_at'])
        or not set(rules['frozen_sha256']).issubset(spec['frozen_sha256'])
        or spec.get('suspension_review') not in spec['frozen_sha256']):
        raise ValueError('Missing or changed current-suspension adapter binding')
    eligible, benchmark, _ = frozen.current_context(spec)
    expected = required_sessions(spec['suspension_review'], spec,
        [r['symbol'] for r in eligible], benchmark.date.tolist())
    if spec.get('required_sessions_by_symbol') != expected:
        raise ValueError('Changed exclusion identity or required source session')
    return spec, models


def prepare(day, context_protocol, suspension_review, maximum_http_requests=0):
    now = datetime.now(timezone.utc); frozen.current_session(day, now)
    rules = registry()
    if frozen.stamp(rules['registered_at']) > now:
        raise ValueError('Suspension adapter registration is in the future')
    eligible, benchmark, _ = frozen.current_context(dict(day=day, context_protocol=context_protocol))
    required = required_sessions(suspension_review,
        dict(day=day, registered_at=now.isoformat(), history_start='2025-01-01'),
        [r['symbol'] for r in eligible], benchmark.date.tolist())
    contract = previous.prepare(day, context_protocol, maximum_http_requests)
    spec = frozen.read(str(contract.relative_to(frozen.ROOT)))
    spec.update(suspension_adapter=REGISTRY, suspension_adapter_sha256=frozen.sha(frozen.ROOT / REGISTRY),
        suspension_review=suspension_review, required_sessions_by_symbol=required)
    spec['frozen_sha256'].update(rules['frozen_sha256'])
    spec['frozen_sha256'].update({p:frozen.sha(frozen.ROOT / p) for p in [REGISTRY, suspension_review]})
    # previous.prepare has just created this uncommitted contract; no old dated
    # contract can reach this write because its write-once guard runs first.
    import json
    contract.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + '\n')
    return contract


def run(protocol):
    spec, _ = load_profile(protocol)
    collector = partial(collect_originals, required_by_symbol=spec['required_sessions_by_symbol'])
    with patch.object(frozen, 'collect_originals', collector):
        return frozen.run(protocol)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    p = commands.add_parser('prepare'); p.add_argument('--day', required=True)
    p.add_argument('--context-protocol', required=True); p.add_argument('--suspension-review', required=True)
    p.add_argument('--maximum-http-requests', type=int, default=0)
    commands.add_parser('run').add_argument('protocol')
    args = parser.parse_args()
    result = prepare(args.day, args.context_protocol, args.suspension_review, args.maximum_http_requests) if args.action == 'prepare' else run(args.protocol)
    print(result.relative_to(frozen.ROOT))
