"""Evaluate one frozen cohort offline from an independently audited public capture."""
import argparse
import socket
from unittest.mock import patch

import pandas as pd

from asr_signal_audit_v87 import committed, path, read, require, sha
from research import observe_required_sessions as observation
from run_cash_conservation_v139 import ROOT


def observe(protocol, capture_manifest, capture_audit):
    committed(protocol)
    committed(capture_audit)
    audit = read(capture_audit)
    source_hashes = path(capture_audit).with_name('source_hashes.json')
    require(sha(source_hashes) == audit['source_hashes_sha256'], 'Changed source inventory')
    inventory = read(source_hashes)
    manifest_path = path(capture_manifest)
    require(sha(manifest_path) == inventory[str(manifest_path.relative_to(ROOT))], 'Manifest missing from source audit')
    manifest = read(manifest_path)
    records = {row['symbol']:row for row in manifest['records']}
    require(len(records) == manifest['requested'], 'Duplicate or missing public-pool identities')

    def local_tables(symbols, start, end, output, *, required_sessions, minimum_rows, **kwargs):
        require(end == manifest['end'] == audit['day'] and manifest['start'] == start,
                'Wrong exact-date public capture')
        required = set(required_sessions) | {end}
        selected = []
        for symbol in symbols:
            row = records.get(symbol)
            if row and row['ok']:
                file = path(row['bars'])
                verified = inventory.get(str(file.relative_to(ROOT)))
                require(verified is not None and sha(file) == row['bars_sha256'] == verified,
                        'Expected independently verified table for ' + symbol)
                dates = pd.read_parquet(file, columns=['date']).date
                if len(dates) >= minimum_rows and required.issubset(dates):
                    selected.append(row)
                    continue
            selected.append(dict(symbol=symbol, ok=False, reason='EXACT_SESSION_COVERAGE_UNAVAILABLE'))
        return selected

    def offline(*args, **kwargs):
        raise AssertionError('Observation from the public capture is offline')

    with (patch.object(observation, 'collect', local_tables),
          patch.object(socket.socket, 'connect', offline),
          patch.object(socket.socket, 'connect_ex', offline),
          patch.object(socket, 'getaddrinfo', offline)):
        observation.observe(protocol)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    parser.add_argument('--manifest', required=True)
    parser.add_argument('--capture-audit', required=True)
    args = parser.parse_args()
    observe(args.protocol, args.manifest, args.capture_audit)
