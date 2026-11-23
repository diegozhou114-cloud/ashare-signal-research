"""Keep frozen completeness extraction while admitting approved cash terms."""
from unittest.mock import patch

import deferred_sleeve_v139 as previous
from physical_replay_v143 import PhysicalReplay


def execute(*args, **kwargs):
    with patch.object(previous, 'PhysicalReplay', PhysicalReplay):
        return previous.execute(*args, **kwargs)
