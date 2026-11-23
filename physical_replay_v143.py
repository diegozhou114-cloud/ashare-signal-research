"""Reuse the complete frozen execution engine with the approved cash ledger."""
from unittest.mock import patch

import physical_replay_v139 as previous
from derived_rights_settlement_v143 import DerivedRightsLedger


class PhysicalReplay(previous.PhysicalReplay):
    def __init__(self, *args, **kwargs):
        with patch.object(previous, 'SimulationLedger', DerivedRightsLedger):
            super().__init__(*args, **kwargs)
