"""Select the new cash event for the independent audit of the frozen replay."""
import socket
import sys
from unittest.mock import patch

import audit_verified_modern_cash_rounding as cash
from asr_signal_audit_v87 import committed
from replay_verified_modern_cash import offline
from run_cash_conservation_v139 import read
import verify_issuer_cash_v190 as audit


def verify(protocol):
    committed(protocol)
    spec = read(protocol)

    def audit_inputs(name):
        if name == protocol:
            return dict(spec, source_terms=spec['tiandiyuan_cash_terms'])
        return read(name)

    with (patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline), patch.object(audit, 'read', audit_inputs),
          patch.object(audit, 'verify_claim', cash.verify_claim)):
        audit.run(protocol)


if __name__ == '__main__':
    verify(sys.argv[1])
