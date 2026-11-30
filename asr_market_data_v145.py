"""Use Tencent's AKShare raw-history source after an Eastmoney failure."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter

from asr_akshare_router_live import run_provider as run_previous_provider
from asr_akshare_router_v79 import bounded_wait
from asr_eastmoney_pairs_v78 import sha, utcnow, write_json
from asr_forward_v53 import main_board
from asr_market_data import ASRDataClient as CanonicalClient
from asr_market_data_v111 import DataRouter as PreviousRouter, coverage, iso_day

TENCENT = 'akshare_tencent_raw'
URL = 'https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get'
PROVIDERS = ('akshare_eastmoney', TENCENT, 'akshare_sina')
PRICE_COLUMNS = ['raw_open', 'raw_close', 'raw_high', 'raw_low']
BAR_LIMIT = 640


def tencent_params(symbol, start, end):
    return {'_var': 'kline_day' + start[:4], 'param': f'{symbol},day,{start},{end},{BAR_LIMIT},',
            'r': '0.8205512681390605'}


def tencent_bars(body, symbol, start, end):
    prefix = tencent_params(symbol, start, end)['_var'] + '='
    text = body.decode('utf-8').strip()
    if not text.startswith(prefix):
        raise ValueError('Unexpected Tencent raw response envelope')
    payload = json.loads(text[len(prefix):].removesuffix(';'))
    if payload.get('code') != 0 or set(payload.get('data') or {}) != {symbol}:
        raise ValueError('Unexpected Tencent security identity')
    data = payload['data'][symbol]
    cells = data.get('day')
    if not isinstance(cells, list) or not 0 < len(cells) <= BAR_LIMIT + 1:
        raise ValueError('Empty or oversized Tencent history')
    if any(not isinstance(r, list) or len(r) < 9 for r in cells):
        raise ValueError('Missing Tencent reported turnover')
    rows = [[iso_day(r[0]), *r[1:6], r[8]] for r in cells]
    bars = pd.DataFrame(rows, columns=['date', *PRICE_COLUMNS, 'volume', 'amount'])
    if (not bars.date.is_unique or not bars.date.is_monotonic_increasing or not bars.date.le(end).all()
        or (len(bars) >= BAR_LIMIT and bars.date.iloc[0] > start)):
        raise ValueError('Unordered, future or truncated Tencent history')
    # This endpoint can pad the prefix with older rows to fill its response limit.
    bars = bars.loc[bars.date.ge(start)].reset_index(drop=True)
    if bars.empty:
        raise ValueError('No Tencent rows in the requested date range')
    for col in bars.columns[1:]:
        bars[col] = pd.to_numeric(bars[col], errors='raise').astype(float)
    bars.amount *= 10000  # Provider reports turnover in ten-thousand yuan.
    prices = bars[PRICE_COLUMNS]
    shares = bars.volume * 100  # Market main-board rows are in lots of 100 shares.
    if (not np.isfinite(bars.iloc[:, 1:]).all().all() or not prices.gt(0).all().all()
        or not bars.raw_high.ge(prices.max(axis=1)).all() or not bars.raw_low.le(prices.min(axis=1)).all()
        or not shares.ge(0).all()):
        raise ValueError('Invalid Tencent dates, OHLC or volume')
    lower = bars.raw_low * (shares - 100).clip(lower=0) * .99 - 50
    upper = bars.raw_high * (shares + 100) * 1.01 + 50
    if not (bars.amount.between(lower, upper) & bars.amount.gt(0)).where(shares.gt(0), bars.amount.eq(0)).all():
        raise ValueError('Tencent reported turnover incompatible with volume and price units')
    return bars


def tencent_worker(request_path):
    request = json.loads(Path(request_path).read_bytes())
    directory = Path(request['directory'])
    symbol, start, end = (request[k] for k in ('symbol', 'start', 'end'))
    result = dict(provider=TENCENT, symbol=symbol, started_at=utcnow(), ok=False)
    http = directory / 'http' / '01'
    http.mkdir(parents=True)
    wire_request = dict(sequence=1, started_at=utcnow(), method='GET', url=URL,
                        params=tencent_params(symbol, start, end), retries=0, redirects_followed=0)
    write_json(http / 'request.json', wire_request)
    receipt = dict(wire_request, ok=False)
    try:
        with requests.Session() as session:
            session.trust_env = False
            session.mount('https://', HTTPAdapter(max_retries=0))
            with session.get(URL, params=wire_request['params'], timeout=(3, 5), allow_redirects=False, stream=True) as response:
                receipt['http_status'] = response.status_code
                payload = bytearray()
                for chunk in response.iter_content(65536):
                    payload.extend(chunk)
                    if len(payload) > 2 * 1024 * 1024:
                        raise ValueError('Tencent response exceeds 2 MiB')
                file = http / 'response.bin'
                with file.open('xb') as stream:
                    stream.write(payload)
                receipt['response_sha256'] = sha(file)
                preview = payload[:2048].lower()
                if (response.is_redirect or response.status_code in (401, 403, 407, 429, 451)
                    or any(marker in preview for marker in (b'<html', b'<!doctype html', b'waf.tencent.com'))):
                    raise PermissionError('Tencent source refused access')
                response.raise_for_status()
                if response.status_code != 200:
                    raise ValueError('Unexpected Tencent HTTP status')
            receipt['ok'] = True
        bars = tencent_bars(payload, symbol, start, end)
        path = directory / 'bars.parquet'
        bars.to_parquet(path, index=False, compression='zstd')
        result.update(ok=True, provider_name=None, bars=str(path), bars_sha256=sha(path), rows=len(bars),
            first=bars.date.iloc[0], last=bars.date.iloc[-1], volume_unit='hands_100_shares',
            amount_unit='CNY_provider_reported_rounded', historical_st_complete=False, historical_pit_complete=False)
    except (ValueError, KeyError, TypeError, OSError, requests.RequestException) as error:
        category = 'UNAVAILABLE' if isinstance(error, (requests.RequestException, PermissionError)) else 'INVALID_DATA'
        result.update(error_type=type(error).__name__, error=str(error)[:1000], category=category)
        if not receipt['ok']:
            receipt.update(error_type=type(error).__name__, error=str(error)[:1000])
    receipt['finished_at'] = utcnow()
    write_json(http / 'receipt.json', receipt)
    result['finished_at'] = utcnow()
    write_json(directory / 'result.json', result)


def run_provider(directory, provider, symbol, start, end):
    if provider != TENCENT:
        return run_previous_provider(directory, provider, symbol, start, end)
    directory.mkdir(parents=True, exist_ok=False)
    request = directory / 'worker_request.json'
    write_json(request, dict(directory=str(directory.resolve()), provider=provider, symbol=symbol, start=start, end=end))
    with (directory / 'worker.log').open('x') as log:
        process = subprocess.Popen([sys.executable, __file__, '--worker', str(request)], stdout=log, stderr=log)
        finished = bounded_wait(process, 12)
    if not finished:
        result = dict(provider=provider, symbol=symbol, ok=False, category='UNAVAILABLE',
                      error_type='HARD_DEADLINE', child_reaped=True)
        write_json(directory / 'deadline.json', result)
        return result
    result = directory / 'result.json'
    if not result.exists() or process.returncode:
        return dict(provider=provider, symbol=symbol, ok=False, category='UNAVAILABLE', error_type='WORKER_EXIT')
    return json.loads(result.read_bytes())


class DataRouter(PreviousRouter):
    def __init__(self, directory, required_sessions=None, minimum_rows=251):
        super().__init__(directory, required_sessions, minimum_rows)
        self.providers = PROVIDERS
        self.invalid_counts[TENCENT] = 0
        self.tencent_read_timeout_retry_available = False

    def fetch(self, symbol, start, end):
        start, end = iso_day(start), iso_day(end)
        required = (end,) if self.required_sessions is None else self.required_sessions
        if not main_board(symbol) or start > end or any(not start <= d <= end for d in required):
            raise ValueError('Invalid main-board identity/range/required sessions')
        directory = self.directory / symbol
        directory.mkdir(parents=True, exist_ok=False)
        attempts, selected, finished = [], None, None
        for provider in self.providers:
            if provider in self.unavailable:
                attempts.append(dict(provider=provider, skipped=True, reason=self.unavailable[provider]))
                continue
            dispatched = time.monotonic()
            result = run_provider(directory / provider, provider, symbol, start, end)
            returned = time.monotonic()
            attempt = dict(provider=provider, worker=result, accepted=False,
                fallback_dispatch_gap_seconds=None if finished is None else dispatched - finished,
                provider_elapsed_seconds=returned-dispatched)
            finished = returned
            if result['ok']:
                try:
                    check = coverage(result, provider, symbol, start, end, required, self.minimum_rows)
                    attempt['coverage'] = check
                    attempt['accepted'] = check['accepted']
                except (ValueError, KeyError, OSError) as error:
                    attempt['validation_error'] = str(error)
            if attempt['accepted']:
                selected = result
                self.invalid_counts[provider] = 0
                if provider == TENCENT:
                    self.tencent_read_timeout_retry_available = True
            elif not result['ok'] and result['category'] == 'UNAVAILABLE':
                error = result.get('error_type', 'UNAVAILABLE')
                # An isolated timeout after usable data should not remove Tencent
                # for every remaining stock. The current stock still fails over.
                retry_on_next_stock = (provider == TENCENT and error == 'ReadTimeout'
                                       and self.tencent_read_timeout_retry_available)
                if retry_on_next_stock:
                    self.tencent_read_timeout_retry_available = False
                else:
                    self.unavailable[provider] = error
            elif not result['ok'] or 'validation_error' in attempt:
                self.invalid_counts[provider] += 1
                if self.invalid_counts[provider] >= 3:
                    self.unavailable[provider] = 'THREE_INVALID_PAIRS'
            attempts.append(attempt)
            if selected is not None:
                break
        receipt = dict(symbol=symbol, start=start, end=end, required_sessions=list(required),
            minimum_rows=self.minimum_rows, ok=selected is not None, selected_provider=selected['provider'] if selected else None,
            attempts=attempts, unavailable_for_remainder_of_run=dict(self.unavailable),
            whole_pair_from_one_provider=True, absence_proves_suspension=False, qualified_win_rate=None)
        write_json(directory / 'route.json', receipt)
        return selected, receipt


class ASRDataClient(CanonicalClient):
    def __init__(self, directory, factor_profile=None, required_sessions=None, minimum_rows=251):
        super().__init__(directory, factor_profile)
        self.router = DataRouter(self.directory / 'vendor', required_sessions, minimum_rows)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        tencent_worker(sys.argv[2])
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--symbol', required=True)
        parser.add_argument('--start', required=True)
        parser.add_argument('--end', required=True)
        parser.add_argument('--output', required=True)
        args = parser.parse_args()
        result = ASRDataClient(args.output).fetch(args.symbol, args.start, args.end)
        print(json.dumps(result, ensure_ascii=False))
        raise SystemExit(0 if result['ok'] else 2)
