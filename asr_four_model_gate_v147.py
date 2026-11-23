"""Route the three-source cohort through the existing signal and evaluation gates."""
import argparse
from contextlib import contextmanager, nullcontext
from functools import wraps
from unittest.mock import patch

import asr_four_model_gate_v141 as legacy
import asr_four_model_gate_v87 as gate
import asr_signal_audit_v146 as audit
from asr_four_model_forward_v146 import REGISTRY, frozen, load_profile, paths


def current_protocol(protocol):
    return audit.read(protocol).get('raw_source_adapter') == REGISTRY


@contextmanager
def current_profile():
    with patch.object(frozen, 'paths', paths), patch.object(frozen, 'load_profile', load_profile):
        yield


def verify(protocol):
    if not current_protocol(protocol):
        return legacy.audit.verify(protocol)
    rebuild = audit.live_source

    @wraps(rebuild)
    def live_source(record, spec, directory, evidence, unavailable, invalid, generated):
        # The original matrix verifier initializes counters only for its two original sources.
        invalid.setdefault(audit.TENCENT, 0)
        return rebuild(record, spec, directory, evidence, unavailable, invalid, generated)

    with patch.object(audit, 'live_source', live_source):
        return audit.verify(protocol)


def validated_audit(protocol):
    if not current_protocol(protocol):
        return legacy.validated_audit(protocol)
    spec, _ = load_profile(protocol)
    legacy_signal = frozen.ROOT/'reports_v3/asr_v86/cohorts'/spec['day']/'signal.json'
    if legacy_signal.exists():
        raise ValueError('Two successful signals exist for the same trading day')
    with current_profile(), patch.object(gate.audit, 'PROTOCOL', REGISTRY):
        return gate.validated_audit(protocol)


def scope_for(protocol):
    return current_profile() if current_protocol(protocol) else nullcontext()


def prepare(protocol, day, context_protocol, source_capture=None, factor_profile=None, maximum_http_requests=0):
    validated_audit(protocol)
    with scope_for(protocol):
        return gate.observation.prepare(protocol,day,context_protocol,source_capture,factor_profile,maximum_http_requests)


def observe(contract):
    protocol = audit.read(contract)['profile']
    validated_audit(protocol)
    with scope_for(protocol):
        return gate.observation.observe(contract)


def evaluate(protocol):
    validated_audit(protocol)
    with scope_for(protocol):
        return gate.observation.evaluate(protocol)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action',required=True)
    commands.add_parser('audit').add_argument('protocol')
    p = commands.add_parser('prepare')
    p.add_argument('protocol')
    p.add_argument('--day',required=True)
    p.add_argument('--context-protocol',required=True)
    p.add_argument('--source-capture')
    p.add_argument('--factor-profile')
    p.add_argument('--maximum-http-requests',type=int,default=0)
    commands.add_parser('observe').add_argument('contract')
    commands.add_parser('evaluate').add_argument('protocol')
    args = parser.parse_args()
    if args.action == 'audit':
        result = verify(args.protocol)
    elif args.action == 'prepare':
        result = prepare(args.protocol,args.day,args.context_protocol,args.source_capture,
            args.factor_profile,args.maximum_http_requests)
    elif args.action == 'observe':
        result = observe(args.contract)
    else:
        result = evaluate(args.protocol)
    print(result.relative_to(audit.frozen.ROOT))
