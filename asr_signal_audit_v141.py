"""Preserve independent source/matrix/ranking audit for the new interval policy."""
from unittest.mock import patch

import asr_signal_audit_v125 as previous
from asr_four_model_forward_v141 import REGISTRY, load_profile


def verify(protocol):
    load_profile(protocol)
    with patch.object(previous, 'REGISTRY', REGISTRY), patch.object(previous, 'load_profile', load_profile):
        return previous.verify(protocol)
