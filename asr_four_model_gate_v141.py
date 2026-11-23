"""Admit audited closed-interval captures while retaining legacy gate dispatch."""
import argparse
from unittest.mock import patch

import asr_four_model_gate_v125 as previous
import asr_signal_audit_v141 as audit
from asr_four_model_forward_v141 import REGISTRY, load_profile


def validated_audit(protocol):
    if 'closed_interval_adapter' not in previous.previous.audit.read(protocol):
        return previous.validated_audit(protocol)
    with patch.object(previous, 'REGISTRY', REGISTRY), patch.object(previous, 'load_profile', load_profile):
        return previous.validated_audit(protocol)


def prepare(protocol, day, context_protocol, source_capture=None, factor_profile=None, maximum_http_requests=0):
    validated_audit(protocol)
    return previous.observation.prepare(protocol, day, context_protocol, source_capture, factor_profile, maximum_http_requests)


def observe(contract):
    validated_audit(previous.previous.audit.read(contract)['profile'])
    return previous.observation.observe(contract)


def evaluate(protocol):
    validated_audit(protocol)
    return previous.observation.evaluate(protocol)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('audit').add_argument('protocol')
    p = commands.add_parser('prepare'); p.add_argument('protocol'); p.add_argument('--day', required=True)
    p.add_argument('--context-protocol', required=True); p.add_argument('--source-capture'); p.add_argument('--factor-profile')
    p.add_argument('--maximum-http-requests', type=int, default=0)
    commands.add_parser('observe').add_argument('contract'); commands.add_parser('evaluate').add_argument('protocol')
    args = parser.parse_args()
    if args.action == 'audit': result = audit.verify(args.protocol)
    elif args.action == 'prepare': result = prepare(args.protocol, args.day, args.context_protocol, args.source_capture, args.factor_profile, args.maximum_http_requests)
    elif args.action == 'observe': result = observe(args.contract)
    else: result = evaluate(args.protocol)
    print(result.relative_to(previous.previous.frozen.audit.ROOT))
