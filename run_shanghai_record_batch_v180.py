"""Replay audited Shanghai record dates using the latest verified rights ledger."""
import socket
import sys
from unittest.mock import patch

import physical_replay_v139 as physical
import run_record_date_census_replay_v172 as replay
from run_modern_cash_batch_v177 import ModernCashLedger, audited_events


def run(protocol):
    def offline(*args, **kwargs):
        raise AssertionError('Historical replay must stay offline')

    with (patch.object(socket.socket,'connect',offline), patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline), patch.object(physical,'SimulationLedger',ModernCashLedger),
          patch.object(replay,'audit_events',audited_events)):
        replay.run(protocol)


if __name__=='__main__':
    run(sys.argv[1])
