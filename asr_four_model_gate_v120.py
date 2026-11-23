"""Dispatch sealed legacy/new capture audits without changing the model stream."""
import argparse

import asr_four_model_gate_v87 as frozen
import asr_four_model_observation_v86 as observation
import asr_signal_audit_v120 as audit
from asr_four_model_forward_v120 import REGISTRY, load_profile


def validated_audit(protocol):
    if 'capture_adapter' not in frozen.audit.read(protocol): return frozen.validated_audit(protocol)
    spec,_ = load_profile(protocol)
    _,public,_ = frozen.audit.forward.paths(spec['day'])
    target = public / 'signal_audit_v87.json'; audit.committed(target)
    receipt = audit.read(target)
    audit.require(receipt['status'] == 'PASS_V87_FOUR_MODEL_SIGNAL_SOURCE_MATRIX_RANKINGS'
        and receipt['protocol'] == protocol and receipt['protocol_sha256'] == audit.sha(protocol)
        and receipt['signal'] == spec['signal'] and receipt['signal_sha256'] == audit.sha(spec['signal'])
        and receipt['audit_protocol'] == REGISTRY and receipt['audit_protocol_sha256'] == audit.sha(REGISTRY),
        'Missing or mismatched session-aware signal audit')
    audit.committed(REGISTRY)
    for name,digest in receipt['evidence_sha256'].items():
        audit.require(audit.sha(name) == digest,'Changed audited evidence: ' + name)
    audit.require(receipt['evidence_sha256'].get(spec['signal']) == receipt['signal_sha256']
        and receipt['evidence_sha256'].get(protocol) == receipt['protocol_sha256'], 'Incomplete audit manifest')
    return receipt


def prepare(protocol,day,context_protocol,source_capture=None,factor_profile=None,maximum_http_requests=0):
    validated_audit(protocol)
    return observation.prepare(protocol,day,context_protocol,source_capture,factor_profile,maximum_http_requests)


def observe(contract):
    validated_audit(audit.read(contract)['profile'])
    return observation.observe(contract)


def evaluate(protocol):
    validated_audit(protocol)
    return observation.evaluate(protocol)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action',required=True)
    commands.add_parser('audit').add_argument('protocol')
    p = commands.add_parser('prepare'); p.add_argument('protocol'); p.add_argument('--day',required=True); p.add_argument('--context-protocol',required=True)
    p.add_argument('--source-capture'); p.add_argument('--factor-profile'); p.add_argument('--maximum-http-requests',type=int,default=0)
    commands.add_parser('observe').add_argument('contract'); commands.add_parser('evaluate').add_argument('protocol')
    args = parser.parse_args()
    if args.action == 'audit': result = audit.verify(args.protocol)
    elif args.action == 'prepare': result = prepare(args.protocol,args.day,args.context_protocol,args.source_capture,args.factor_profile,args.maximum_http_requests)
    elif args.action == 'observe': result = observe(args.contract)
    else: result = evaluate(args.protocol)
    print(result.relative_to(frozen.audit.ROOT))
