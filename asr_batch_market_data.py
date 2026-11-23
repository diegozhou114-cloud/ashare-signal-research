"""Fetch daily raw history in free TickFlow batches, with per-stock AKShare fallback."""
import argparse
import json
from datetime import datetime
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter

from asr_akshare_router_v79 import bounded_wait
from asr_eastmoney_pairs_v78 import sha, utcnow, write_json
from asr_forward_v53 import main_board
from asr_market_data_v111 import coverage, iso_day
from asr_open_market_data import ASRDataClient as FallbackClient

PROVIDER = 'tickflow_free_raw'
URL = 'https://free-api.tickflow.org/v1/klines/batch'
LOCAL = ZoneInfo('Asia/Shanghai')
BATCH_SIZE = 100


def source_symbol(stock):
    return stock[2:] + '.' + stock[:2].upper()


def parameters(symbols, start, end):
    def epoch(clock):
        return int(datetime.fromisoformat(clock).replace(tzinfo=LOCAL).timestamp() * 1000)

    return dict(symbols=','.join(map(source_symbol, symbols)), period='1d', adjust='none', count=640,
                start_time=epoch(start + 'T00:00:00'), end_time=epoch(end + 'T23:59:59.999'))


def normalize(data, start, end):
    columns = ['timestamp', 'open', 'close', 'high', 'low', 'volume', 'amount']
    frame = pd.DataFrame({name: data[name] for name in columns})
    if frame.empty or len(frame) >= 640:
        raise ValueError('Missing or truncated TickFlow history')
    times = pd.to_datetime(frame.pop('timestamp'), unit='ms', utc=True)
    frame.insert(0, 'date', times.dt.tz_convert(LOCAL).dt.strftime('%Y-%m-%d'))
    if not frame.date.is_unique or not frame.date.is_monotonic_increasing or not frame.date.between(start, end).all():
        raise ValueError('Invalid TickFlow dates')
    frame[columns[1:]] = frame[columns[1:]].apply(pd.to_numeric, errors='raise')
    prices = frame[['open', 'close', 'high', 'low']]
    shares = frame.volume * 100
    if (not np.isfinite(frame[columns[1:]]).all().all() or not prices.gt(0).all().all()
            or not frame.high.ge(prices.max(axis=1)).all() or not frame.low.le(prices.min(axis=1)).all()
            or not shares.ge(0).all()):
        raise ValueError('Invalid TickFlow quote or shares')
    lower = frame.low * (shares - 100).clip(lower=0) - 50
    upper = frame.high * (shares + 100) + 50
    if not (frame.amount.between(lower, upper) & frame.amount.gt(0)).where(shares.gt(0), frame.amount.eq(0)).all():
        raise ValueError('Inconsistent TickFlow turnover units')
    return frame.rename(columns={key: 'raw_' + key for key in prices})


def worker(contract_path):
    spec = json.loads(contract_path.read_text())
    directory = contract_path.parent
    symbols, start, end = spec['symbols'], spec['start'], spec['end']
    request = dict(url=URL, params=parameters(symbols, start, end), started_at=utcnow())
    write_json(directory / 'request.json', request)
    outcome = dict(available=False, selected={}, missing={})
    try:
        with requests.Session() as session:
            session.trust_env = False
            session.mount('https://', HTTPAdapter(max_retries=0))
            with session.get(URL, params=request['params'], timeout=(3, 5), allow_redirects=False, stream=True) as response:
                outcome['http_status'] = response.status_code
                if response.status_code != 200:
                    raise ValueError('TickFlow HTTP status ' + str(response.status_code))
                body = bytearray()
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if len(body) > 12 * 1024 * 1024:
                        raise ValueError('Oversized TickFlow response')
        wire = directory / 'response.bin'
        with wire.open('xb') as stream:
            stream.write(body)
        outcome['response_sha256'] = sha(wire)
        payload = json.loads(body)['data']
        if not isinstance(payload, dict) or not set(payload).issubset(map(source_symbol, symbols)):
            raise ValueError('Unrequested identity in TickFlow response')
        outcome['available'] = True
        for symbol in symbols:
            try:
                bars = normalize(payload[source_symbol(symbol)], start, end)
                target = directory / (symbol + '.parquet')
                bars.to_parquet(target, index=False)
                outcome['selected'][symbol] = dict(provider=PROVIDER, symbol=symbol, ok=True, provider_name=None,
                    bars=str(target.resolve()), bars_sha256=sha(target), rows=len(bars))
            except (KeyError, ValueError, TypeError) as error:
                outcome['missing'][symbol] = str(error)
    except (KeyError, TypeError, ValueError, requests.RequestException) as error:
        outcome['reason'] = type(error).__name__ + ': ' + str(error)
    outcome['finished_at'] = utcnow()
    write_json(directory / 'result.json', outcome)


def fetch_group(directory, symbols, start, end):
    directory.mkdir(parents=True)
    contract = directory / 'worker_request.json'
    write_json(contract, dict(symbols=symbols, start=start, end=end))
    with (directory / 'worker.log').open('x') as log:
        process = subprocess.Popen([sys.executable, __file__, '--worker', str(contract)], stdout=log, stderr=log)
        finished = bounded_wait(process, 12)
    result = directory / 'result.json'
    if finished and process.returncode == 0 and result.exists():
        return json.loads(result.read_text())
    fallback = dict(available=False, selected={}, missing={}, child_reaped=True,
                    reason='WORKER_EXIT' if finished else 'HARD_DEADLINE')
    write_json(directory / 'failure.json', fallback)
    return fallback


class BatchRouter:
    def __init__(self, fallback, minimum_rows):
        self.fallback, self.minimum_rows = fallback, minimum_rows
        self.unavailable = fallback.unavailable
        self.current = {}

    def fetch(self, symbol, start, end):
        candidate = self.current.get(symbol)
        if candidate:
            try:
                check = coverage(candidate, PROVIDER, symbol, start, end, [end], self.minimum_rows)
            except (OSError, ValueError, KeyError):
                check = {'accepted': False}
            if check['accepted']:
                return candidate, dict(ok=True, selected_provider=PROVIDER, coverage=check)
        return self.fallback.fetch(symbol, start, end)


def reusable_rows(previous, symbols, start, end, minimum_rows):
    previous = Path(previous).resolve()
    if not previous.is_dir():
        raise ValueError('Previous capture directory does not exist')
    bases = previous / 'reused_sources.json'
    rows = json.loads(bases.read_text()) if bases.exists() else []
    for symbol in symbols:
        terminal = previous / 'canonical' / symbol / 'result.json'
        try:
            rows.append(json.loads(terminal.read_text()))
        except (FileNotFoundError, json.JSONDecodeError):
            continue
    known = {}
    for row in rows:
        if not row['ok'] or row['symbol'] not in symbols or row['start'] != start or row['end'] != end:
            continue
        target = Path(row['bars'])
        if sha(target) != row['bars_sha256']:
            raise ValueError('Changed source table for ' + row['symbol'])
        dates = pd.read_parquet(target, columns=['date']).date
        if (len(dates) >= minimum_rows and len(dates) == row['rows'] and dates.is_unique
                and dates.is_monotonic_increasing and dates.between(start, end).all() and dates.iloc[-1] == end):
            known[row['symbol']] = row
    return known


def collect(symbols, start, end, output, minimum_rows=251, previous=None):
    start, end = iso_day(start), iso_day(end)
    if (not symbols or len(symbols) != len(set(symbols)) or not all(map(main_board, symbols))
            or not start <= end or not 1 <= minimum_rows <= 639):
        raise ValueError('Invalid stock identities, range or minimum rows')
    known = reusable_rows(previous, set(symbols), start, end, minimum_rows) if previous is not None else {}
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=False)
    if known:
        write_json(output / 'reused_sources.json', list(known.values()))
    client = FallbackClient(output, minimum_rows=minimum_rows)
    router = BatchRouter(client.router, minimum_rows)
    client.router = router
    results, batch_available = dict(known), True
    pending = [symbol for symbol in symbols if symbol not in known]
    for offset in range(0, len(pending), BATCH_SIZE):
        group = pending[offset:offset + BATCH_SIZE]
        if batch_available:
            batch = fetch_group(output / 'tickflow' / str(offset // BATCH_SIZE), group, start, end)
            batch_available = batch['available']
            router.current = batch['selected'] if batch_available else {}
        for symbol in group:
            results[symbol] = client.fetch(symbol, start, end)
    results = [results[symbol] for symbol in symbols]
    write_json(output / 'manifest.json', dict(start=start, end=end, requested=len(symbols),
               completed=sum(r['ok'] for r in results), source_complete=all(r['ok'] for r in results),
               reused=len(known), records=results, qualified_win_rate=None))
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--symbols', type=Path, help='One main-board symbol per line')
    parser.add_argument('--start')
    parser.add_argument('--end')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--previous', type=Path, help='Reuse valid stocks from an earlier capture directory')
    args = parser.parse_args()
    if args.worker:
        worker(args.worker)
    else:
        if not all((args.symbols, args.start, args.end, args.output)):
            parser.error('--symbols, --start, --end and --output are required')
        symbols = args.symbols.read_text().split()
        records = collect(symbols, args.start, args.end, args.output, previous=args.previous)
        print(f'{sum(r["ok"] for r in records)} / {len(records)} stocks')
        raise SystemExit(0 if all(r['ok'] for r in records) else 2)
