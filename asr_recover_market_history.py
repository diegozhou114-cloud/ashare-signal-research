"""Resume an incomplete v146 capture as a retrospective data diagnostic."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
from itertools import zip_longest
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import pandas as pd

from asr_eastmoney_pairs_v78 import ROOT, sha, utcnow, write_json
from asr_four_model_forward_v146 import MAXIMUM_PER_SYMBOL, collect_originals, paths
from asr_forward_v53 import main_board
from asr_signal_audit_v87 import committed, path, read, stamp


def load(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        if sha(path(file)) != digest:
            raise ValueError('Changed recovery input: ' + file)
    original = read(spec['capture_protocol'])
    original_data, original_report, original_contract = paths(original['day'])
    if (path(spec['capture_protocol']) != original_contract
            or path(original['data_directory']) != original_data
            or original['history_start'] != '2025-01-01'
            or stamp(spec['registered_at']) <= stamp(original['registered_at'])
            or datetime.now(timezone.utc) < stamp(spec['registered_at'])):
        raise ValueError('Unexpected original capture or recovery clock')
    failure = read(original_report / 'failed_capture.json')
    records = read(original_report / 'sources.json')
    universe = {row['symbol'] for row in read(spec['universe']) if row['reason'] is None}
    if (failure['status'] != 'INCOMPLETE_CURRENT_SOURCE_NO_SIGNAL'
            or (original_report / 'signal.json').exists()
            or len(records) != len(universe)
            or {row['symbol'] for row in records} != universe
            or not universe or not all(map(main_board, universe))
            or sum(row['ok'] for row in records) != failure['known_sources']):
        raise ValueError('Recovery does not match the sealed failed capture')
    symbols = [symbol for pair in zip_longest(sorted(s for s in universe if s.startswith('sh')),
                                               sorted(s for s in universe if s.startswith('sz')))
               for symbol in pair if symbol]
    return original, original_data, records, symbols, path(spec['recovery_directory']), failure['new_http_requests']


def verify_bar(root, symbol, record, original):
    canonical = root / 'live' / 'canonical' / symbol
    table = canonical / 'bars.parquet'
    saved = read(canonical / 'result.json')
    if (saved != record or saved['symbol'] != symbol or not saved['ok']
            or saved['start'] != original['history_start'] or saved['end'] != original['day']
            or path(saved['bars']) != table or sha(table) != saved['bars_sha256']):
        raise ValueError('Invalid canonical receipt: ' + symbol)
    dates = pd.read_parquet(table, columns=['date']).date
    required = original['required_sessions_by_symbol'].get(symbol, [original['day']])
    if (dates.empty or len(dates) != saved['rows'] or not dates.is_unique or not dates.is_monotonic_increasing
            or not dates.between(original['history_start'], original['day']).all()):
        raise ValueError('Invalid canonical dates: ' + symbol)
    return set(required).issubset(dates) and dates.iloc[-1] == required[-1]


def inventory(root, original, original_data, records, symbols):
    known = {}
    for row in records:
        if row['ok']:
            symbol = row['symbol']
            record = {key: value for key, value in row.items() if key != 'source_mode'}
            if not verify_bar(original_data, symbol, record, original):
                raise ValueError('Original recovery candidate lacks required dates: ' + symbol)
            known[symbol] = record
    initial = len(known)
    attempted, requests = Counter(), 0
    for batch in sorted(root.glob('batch-*')):
        if not (batch / 'start.json').exists():
            continue
        start = read(batch / 'start.json')
        for symbol in start['symbols']:
            terminal = batch / 'live' / 'canonical' / symbol / 'result.json'
            if (batch / 'live' / 'vendor' / symbol).exists():
                attempted[symbol] += 1
            try:
                record = read(terminal)
            except (FileNotFoundError, json.JSONDecodeError):
                # The collector may have stopped while writing this file.
                continue
            if record['ok'] and verify_bar(batch, symbol, record, original):
                known.setdefault(symbol, record)
        requests += sum(1 for _ in batch.glob('live/**/http/*/request.json'))
    pending = [symbol for symbol in symbols if symbol not in known]
    pending.sort(key=attempted.__getitem__)
    return known, pending, initial, requests


def summary(original, known, pending, initial, requests):
    return dict(status='HISTORICAL_SOURCE_COMPLETE' if not pending else 'HISTORICAL_SOURCE_INCOMPLETE',
                day=original['day'], checked_at=utcnow(), requested=len(known) + len(pending),
                original_sources=initial, recovered_sources=len(known) - initial,
                missing_symbols=pending, new_http_requests=requests,
                known_by_provider=dict(Counter(row['raw_provider'] for row in known.values())),
                prospective_signal=False, qualified_win_rate=None)


def publish_json(target, value):
    with NamedTemporaryFile(mode='w', dir=target.parent, suffix='.tmp', delete=False) as handle:
        json.dump(value, handle, ensure_ascii=False, allow_nan=False)
        handle.write('\n')
    Path(handle.name).replace(target)


def run(protocol, limit=None):
    original, original_data, records, symbols, root, original_requests = load(protocol)
    if limit is not None and limit < 1:
        raise ValueError('Batch size must be positive')
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        known, pending, initial, requests = inventory(root, original, original_data, records, symbols)
        if limit is None:
            return summary(original, known, pending, initial, requests)
        if not pending:
            publish_json(root / 'canonical_manifest.json', [known[symbol] for symbol in symbols])
            return summary(original, known, pending, initial, requests)
        budget = original['maximum_http_requests'] - original_requests - requests
        selected = pending[:min(limit, max(0, budget // MAXIMUM_PER_SYMBOL))]
        if not selected:
            raise ValueError('No remaining request budget in the original capture contract')
        batch = root / ('batch-' + utcnow().replace(':', '').replace('+', '-'))
        batch.mkdir()
        maximum = len(selected) * MAXIMUM_PER_SYMBOL
        publish_json(batch / 'start.json', dict(started_at=utcnow(), symbols=selected, maximum_http_requests=maximum))
        required = {s: days for s, days in original['required_sessions_by_symbol'].items() if s in selected}
        rows, count = collect_originals(selected, {}, batch, original['day'], maximum, required_by_symbol=required)
        write_json(batch / 'finish.json', dict(finished_at=utcnow(), rows=rows, http_requests=count))
        for record in rows:
            if record['ok']:
                saved = {key: value for key, value in record.items() if key != 'source_mode'}
                if not verify_bar(batch, record['symbol'], saved, original):
                    raise ValueError('Recovered source lacks required dates: ' + record['symbol'])
                known[record['symbol']] = saved
        pending = [symbol for symbol in pending if symbol not in known]
        result = summary(original, known, pending, initial, requests + count)
        write_json(batch / 'coverage.json', result)
        if not pending:
            publish_json(root / 'canonical_manifest.json', [known[symbol] for symbol in symbols])
        return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    parser.add_argument('--limit', type=int, help='Request at most this many pending stocks. Omit for coverage status.')
    args = parser.parse_args()
    result = run(args.protocol, args.limit)
    print(json.dumps(dict(result, missing_symbols=len(result['missing_symbols'])), ensure_ascii=False))
