"""Continue the published whole-share and pure-cash replay with another verified event."""
import socket
import sys
from unittest.mock import patch

from asr_signal_audit_v87 import committed
from audit_verified_modern_cash_rounding import verify_claim
from replay_verified_modern_cash import offline
import replay_tiandiyuan_cash_v248 as prior
from run_cash_conservation_v139 import read, sha


def run(action, protocol):
    committed(protocol)
    spec = read(protocol)
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    audit = prior.stock_exit.prior.audit

    def input_for_replay(name):
        return dict(spec, tiandiyuan_cash_terms=spec['new_cash_source']) if name == protocol else read(name)

    def input_for_audit(name):
        return dict(spec, source_terms=spec['new_cash_source']) if name == protocol else read(name)

    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline),
          patch.object(prior.stock_exit.huatai, 'HuataiReplay', prior.stock_exit.StockDividendExitReplay),
          patch.object(prior, 'read', input_for_replay), patch.object(audit, 'read', input_for_audit),
          patch.object(audit, 'verify_claim', verify_claim)):
        {'replay': prior.replay, 'audit': audit.run}[action](protocol)


if __name__ == '__main__':
    run(*sys.argv[1:])
