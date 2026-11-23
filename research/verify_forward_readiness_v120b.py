"""Supply the remaining explicitly synthetic v111 metadata to legacy fixtures."""
import socket
import sys
from unittest.mock import patch

from research import verify_forward_readiness_v120a as base


def run(protocol):
    spec = base.read(protocol)
    profile = base.read(spec['reference_profile'])
    routes = {(base.ROOT / profile['data_directory'] / 'live/vendor' / symbol / 'route.json').resolve()
              for symbol in spec['raw_reconstruction_symbols']}
    original_read = base.auditor.read

    def fixture_metadata(file):
        value = original_read(file)
        if base.auditor.path(file).resolve() in routes:
            assert 'absence_proves_suspension' not in value
            # This is a routing-policy assertion, never evidence of suspension.
            return dict(value, absence_proves_suspension=False)
        return value

    with patch.object(base.auditor, 'read', side_effect=fixture_metadata):
        return base.run(protocol)


if __name__ == '__main__':
    def offline(*args, **kwargs):
        raise AssertionError('Readiness audit is offline')
    with patch.object(socket.socket, 'connect', offline), patch.object(socket.socket, 'connect_ex', offline), patch.object(socket, 'getaddrinfo', offline):
        run(sys.argv[1])
