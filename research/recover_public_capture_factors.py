"""Repair partial public captures by fetching only their missing Sina factors."""
import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
import time

import pandas as pd

from asr_batch_market_data import PROVIDER as TICKFLOW
from asr_eastmoney_pairs_v78 import write_json
from asr_forward_v53 import current_session
from asr_market_data_v111 import coverage
from asr_market_data_v145 import TENCENT
from asr_open_market_data import BAOSTOCK
from asr_signal_audit_v87 import committed, path, read, require, sha
from asr_sina_factors_v79 import canonical_bars, collect_one


RAW_PROVIDERS = {TICKFLOW, 'akshare_eastmoney', TENCENT, BAOSTOCK}


def recoverable(row):
    error = str(row.get('error', ''))
    return (not row['ok'] and row['raw_provider'] in RAW_PROVIDERS
            and error.startswith(('Factor source unavailable', 'Factor source failed'))
            and 'AccessRestricted' not in error)


def archived_raw(capture, symbol, provider):
    if provider == TICKFLOW:
        matches = list((capture / 'tickflow').glob(f'*/{symbol}.parquet'))
        require(len(matches) == 1, 'Missing or duplicate archived TickFlow table')
        table, = matches
        receipt = read(table.with_name('result.json'))
        require(receipt['available'], 'Unavailable archived TickFlow batch')
        raw = receipt['selected'][symbol]
    else:
        vendor = capture / 'vendor' / symbol
        receipt = read(vendor / ('raw_fallback.json' if provider == BAOSTOCK else 'route.json'))
        require(receipt['symbol'] == symbol and receipt['selected_provider'] == provider,
                'Unexpected archived raw-source selection')
        table = vendor / provider / 'bars.parquet'
        raw = read(table.with_name('result.json'))
    require(raw['ok'] and path(raw['bars']) == table.resolve(), 'Unexpected archived raw-source table')
    return raw


def repair_row(row, capture, output):
    symbol, start, day = row['symbol'], row['start'], row['end']
    require(recoverable(row) and read(capture / 'canonical' / symbol / 'result.json') == row,
            'Wrong original factor-only failure')
    provider = row['raw_provider']
    raw = archived_raw(capture, symbol, provider)
    require(coverage(raw, provider, symbol, start, day, [day], 1)['accepted'],
            'Archive lacks the required session')
    response = collect_one(output / 'factors' / symbol, symbol)
    if not response['ok']:
        return None, response.get('error_type', 'UNKNOWN_FAILURE')
    factor_file = path(response['factors'])
    require(sha(factor_file) == response['factors_sha256'], 'Changed factor file')
    bars = canonical_bars(pd.read_parquet(path(raw['bars'])), pd.read_parquet(factor_file), day)
    target = output / 'canonical' / symbol / 'bars.parquet'
    target.parent.mkdir(parents=True)
    bars.to_parquet(target, index=False)
    updated = {key: value for key, value in row.items() if key not in ('error', 'reason')}
    updated.update(ok=True, bars=str(target), bars_sha256=sha(target), rows=len(bars),
        provider_name=raw.get('provider_name'), factor_origin='NEW_BOUNDED_SINA_FACTOR_CALL',
        factor_source_sha256=response['source_response_sha256'], raw_source_sha256=raw['bars_sha256'],
        raw_capture_archive=str(capture))
    write_json(target.with_name('result.json'), updated)
    return updated, None


def recover(protocol, capture, output, previous):
    committed(protocol)
    spec, capture, output = read(protocol), path(capture), path(output)
    day, start = spec['day'], spec['start']
    current_session(day, datetime.now(timezone.utc))
    for file, digest in spec['frozen_sha256'].items():
        require(sha(file) == digest, 'Changed full-pool capture input')
    require(str(capture.relative_to(path('.'))) == spec['data_directory'], 'Wrong original public capture')
    skip = set()
    for directory in previous:
        checkpoint = read(path(directory) / 'recovery.json')
        require(checkpoint['original'] == str(capture) and checkpoint['capture_protocol_sha256'] == sha(protocol),
                'Wrong parent recovery identity')
        require(all(row['error_type'] != 'AccessRestricted' for row in checkpoint['outcomes']),
                'Sina refused access during recovery')
        skip.update(row['symbol'] for row in checkpoint['outcomes'] if row['ok'])
    pending, access_refused = [], False
    for symbol in spec['symbols']:
        receipt = capture / 'canonical' / symbol / 'result.json'
        try:
            row = read(receipt)
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        if not row['ok'] and row.get('error') == 'Factor source failed: AccessRestricted':
            access_refused = True
        if symbol not in skip and recoverable(row):
            require((row['symbol'], row['start'], row['end']) == (symbol, start, day), 'Wrong recovery identity')
            pending.append(row)
    output.mkdir(parents=True, exist_ok=False)
    consecutive_failures, outcomes, stopped = 0, [], access_refused
    dispatch_lock, last_dispatch = threading.Lock(), 0.0

    def attempt(row):
        nonlocal last_dispatch
        with dispatch_lock:
            time.sleep(max(0, .5 - (time.monotonic() - last_dispatch)))
            last_dispatch = time.monotonic()
        return repair_row(row, capture, output)

    jobs = iter(pending)
    with ThreadPoolExecutor(max_workers=2) as executor:
        active = {}
        while True:
            while not stopped and len(active) < 2:
                row = next(jobs, None)
                if row is None:
                    break
                active[executor.submit(attempt, row)] = row['symbol']
            if not active:
                break
            done, _ = wait(active, return_when=FIRST_COMPLETED)
            for future in done:
                symbol = active.pop(future)
                updated, error = future.result()
                outcomes.append(dict(symbol=symbol, ok=updated is not None, error_type=error))
                consecutive_failures = consecutive_failures + 1 if error else 0
                stopped |= error == 'AccessRestricted' or consecutive_failures >= 3
                if error or len(outcomes) % 100 == 0:
                    print('Factor attempts', len(outcomes), 'recovered',
                          sum(r['ok'] for r in outcomes), 'last error', error, flush=True)
    write_json(output / 'recovery.json', dict(day=day, pending_at_start=len(pending), outcomes=outcomes,
               stopped=stopped, original_access_refused=access_refused,
               original=str(capture), capture_protocol_sha256=sha(protocol)))
    print('Factor attempts', len(outcomes), 'recovered', sum(r['ok'] for r in outcomes), flush=True)


def assemble(protocol, capture, output, recovered):
    committed(protocol)
    spec, capture, output = read(protocol), path(capture), path(output)
    manifest = read(capture / 'manifest.json')
    require((manifest['start'], manifest['end']) == (spec['start'], spec['day']), 'Wrong finished capture')
    rows = {row['symbol']: row for row in manifest['records']}
    require(list(rows) == spec['symbols'] and len(rows) == manifest['requested'], 'Wrong public scope')
    for directory in recovered:
        root = path(directory)
        checkpoint = read(root / 'recovery.json')
        require(checkpoint['original'] == str(capture) and checkpoint['capture_protocol_sha256'] == sha(protocol),
                'Wrong parent recovery identity')
        for outcome in checkpoint['outcomes']:
            symbol = outcome['symbol']
            if outcome['ok']:
                require(not rows[symbol]['ok'], 'Unexpected successful-record replacement')
                row = read(root / 'canonical' / symbol / 'result.json')
                require(row['ok'] and (row['symbol'], row['start'], row['end']) == (
                    symbol, spec['start'], spec['day']), 'Wrong recovered record')
                rows[symbol] = row
    records = list(rows.values())
    completed = sum(row['ok'] for row in records)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / 'manifest.json', dict(manifest, records=records, completed=completed,
                                             source_complete=completed == len(records)))
    print('Completed', completed, 'of', len(records), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('recover', 'assemble'))
    parser.add_argument('protocol')
    parser.add_argument('capture')
    parser.add_argument('output')
    parser.add_argument('evidence_directories', nargs='*')
    args = parser.parse_args()
    {'recover': recover, 'assemble': assemble}[args.action](
        args.protocol, args.capture, args.output, args.evidence_directories)
