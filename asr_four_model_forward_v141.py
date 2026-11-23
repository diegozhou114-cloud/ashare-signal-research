"""Current full-pool capture admitting reviewed closed vendor intervals."""
import argparse
import json
from datetime import datetime, timezone
from unittest.mock import patch

import asr_four_model_forward_v125 as previous
from asr_suspension_policy_v141 import required_sessions

frozen = previous.frozen
REGISTRY = 'research/asr_v141_closed_interval_adapter.json'


def registry():
    frozen.committed(frozen.ROOT / REGISTRY)
    rules = frozen.read(REGISTRY)
    for name, digest in rules['frozen_sha256'].items():
        frozen.checked(name, digest); frozen.committed(frozen.ROOT / name)
    return rules


def load_profile(protocol):
    rules = registry()
    with patch.object(previous, 'required_sessions', required_sessions):
        spec, models = previous.load_profile(protocol)
    if (spec.get('closed_interval_adapter') != REGISTRY
        or spec.get('closed_interval_adapter_sha256') != frozen.sha(frozen.ROOT / REGISTRY)
        or frozen.stamp(spec['registered_at']) < frozen.stamp(rules['registered_at'])
        or not set(rules['frozen_sha256']).issubset(spec['frozen_sha256'])):
        raise ValueError('Unbound closed-interval prospective adapter')
    return spec, models


def prepare(day, context_protocol, suspension_review, maximum_http_requests=0):
    now = datetime.now(timezone.utc); frozen.current_session(day, now)
    rules = registry()
    if frozen.stamp(rules['registered_at']) > now:
        raise ValueError('Future closed-interval adapter')
    with patch.object(previous, 'required_sessions', required_sessions):
        contract = previous.prepare(day, context_protocol, suspension_review, maximum_http_requests)
    spec = frozen.read(str(contract.relative_to(frozen.ROOT)))
    spec.update(closed_interval_adapter=REGISTRY, closed_interval_adapter_sha256=frozen.sha(frozen.ROOT / REGISTRY))
    spec['frozen_sha256'].update(rules['frozen_sha256'])
    spec['frozen_sha256'][REGISTRY] = frozen.sha(frozen.ROOT / REGISTRY)
    contract.write_text(json.dumps(spec, ensure_ascii=False, indent=2) + '\n')
    return contract


def run(protocol):
    load_profile(protocol)
    with patch.object(previous, 'required_sessions', required_sessions):
        return previous.run(protocol)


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
