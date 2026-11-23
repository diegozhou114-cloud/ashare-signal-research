"""Audit bound announced-suspension coverage plus the frozen matrix/rankings."""
from unittest.mock import patch

import asr_signal_audit_v120 as previous
from asr_four_model_forward_v124 import REGISTRY, load_profile
from asr_route_audit_v124 import routing

original_live_source = previous.live_source


def live_source(record, spec, directory, evidence, unavailable, invalid_counts, generated):
    bars, name, count = original_live_source(record, spec, directory, evidence, unavailable, invalid_counts, generated)
    required = spec['required_sessions_by_symbol'].get(record['symbol'])
    previous.require(not required or not bars.date.gt(required[0]).any(),
        'Reconstructed trading bars contradict reviewed suspension')
    return bars, name, count


def verify(protocol):
    load_profile(protocol)
    with (patch.object(previous, 'REGISTRY', REGISTRY), patch.object(previous, 'load_profile', load_profile),
          patch.object(previous, 'routing', routing), patch.object(previous, 'live_source', live_source)):
        return previous.verify(protocol)
