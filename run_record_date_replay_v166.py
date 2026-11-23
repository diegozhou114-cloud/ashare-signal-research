"""Replay new date-only original evidence with the current historical rights ledger."""
import socket
import sys
from unittest.mock import patch

import physical_replay_v139 as physical
import run_record_date_replay_v156 as engine
from run_entitlement_replay_v161 import CombinedLedger, jiajia_events, tongfang_cash


def run(protocol):
    previous_events = engine.prior_events

    def all_prior_events():
        return previous_events() + jiajia_events() + tongfang_cash()

    def offline(*args, **kwargs):
        raise AssertionError('Historical replay must stay offline')

    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline), patch.object(physical, 'SimulationLedger', CombinedLedger),
          patch.object(engine, 'prior_events', all_prior_events)):
        engine.run(protocol)


if __name__ == '__main__':
    run(sys.argv[1])
