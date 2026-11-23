"""Run the frozen forward workflow with verified exchange suspension evidence."""
import argparse
from unittest.mock import patch

import asr_four_model_forward_v141 as prior
import asr_four_model_forward_v146 as forward
import asr_four_model_gate_v147 as gate
import asr_quote_observation_v164 as observation
from asr_sse_suspension_policy_v237 import ROOT, required_sessions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='action',required=True)
    capture = commands.add_parser('prepare')
    capture.add_argument('--day',required=True)
    capture.add_argument('--context-protocol',required=True)
    capture.add_argument('--suspension-review',required=True)
    capture.add_argument('--maximum-http-requests',type=int,required=True)
    for name in ('run','audit','evaluate'):
        commands.add_parser(name).add_argument('protocol')
    observe = commands.add_parser('prepare-observation')
    observe.add_argument('protocol')
    observe.add_argument('--day',required=True)
    observe.add_argument('--context-protocol',required=True)
    observe.add_argument('--source-capture')
    observe.add_argument('--maximum-http-requests',type=int,default=0)
    commands.add_parser('observe').add_argument('contract_path')
    commands.add_parser('statistics').add_argument('context_protocol')
    args = vars(parser.parse_args())
    operation = args.pop('action')
    actions = {
        'prepare':forward.prepare, 'run':forward.run, 'audit':gate.verify,
        'prepare-observation':observation.prepare, 'observe':observation.observe,
        'evaluate':observation.evaluate, 'statistics':observation.statistics,
    }
    with patch.object(prior,'required_sessions',required_sessions):
        result = actions[operation](**args)
    print(result.relative_to(ROOT))


if __name__=='__main__':
    main()
