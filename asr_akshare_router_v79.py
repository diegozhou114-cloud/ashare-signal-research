"""AKShare Eastmoney/Sina pair routing with hard deadlines and raw evidence.

Each provider runs in its own process. No field-level mixing, retry, or Tencent
proxy fallback. SDK interpolation is checked against original source rows.
"""
import ast
from datetime import datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlparse

import numpy as np
import pandas as pd
import requests

from asr_eastmoney_pairs_v78 import AccessRestricted, sha, utcnow, validate_pair, write_json
from asr_forward_v53 import main_board, normalize_pair

PROVIDERS = ('akshare_eastmoney', 'akshare_sina')
HOSTS = {'akshare_eastmoney': {'push2his.eastmoney.com'},
         'akshare_sina': {'finance.sina.com.cn', 'stock.finance.sina.com.cn'}}
LIMITS = {'akshare_eastmoney': 2, 'akshare_sina': 5}
DEADLINES = {'akshare_eastmoney': 12, 'akshare_sina': 25}


def factor_payload(text, symbol):
    match = re.fullmatch(r'\s*(?:var\s+)?([\w$]+)\s*=\s*(.*?)\s*;?\s*', text, re.S)
    if not match or symbol not in match[1]:
        raise ValueError('Sina factor identity/assignment missing')
    literal = match[2].rstrip(';').strip()
    try:
        value = json.loads(literal)
    except json.JSONDecodeError:
        value = ast.literal_eval(literal)
    rows = value.get('data') if isinstance(value, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ValueError('No actual adjustment factors')
    checked = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError('Invalid factor row')
        day = datetime.strptime(row[0], '%Y-%m-%d').strftime('%Y-%m-%d')
        factor = float(row[1])
        if not np.isfinite(factor) or factor <= 0:
            raise ValueError('Invalid adjustment factor')
        checked.append([day, factor])
    if len({r[0] for r in checked}) != len(checked):
        raise ValueError('Duplicate factor date')
    return match[1], dict(data=checked)


def canonical(frame, volume_in_shares=False):
    aliases = {'日期': 'date', '开盘': 'open', '收盘': 'close', '最高': 'high',
               '最低': 'low', '成交量': 'volume', '成交额': 'amount'}
    result = frame.rename(columns=aliases)[['date', 'open', 'close', 'high', 'low', 'volume', 'amount']].copy()
    result['date'] = pd.to_datetime(result.date).dt.strftime('%Y-%m-%d')
    for column in result.columns[1:]:
        result[column] = pd.to_numeric(result[column], errors='raise')
    if volume_in_shares:
        result['volume'] /= 100
    return result.reset_index(drop=True)


def same_values(left, right):
    if left.date.tolist() != right.date.tolist():
        raise ValueError('SDK inserted, dropped or shifted source dates')
    for col in ('open', 'close', 'high', 'low', 'volume', 'amount'):
        if not np.allclose(left[col], right[col], rtol=0, atol=1e-8, equal_nan=False):
            raise ValueError('SDK/source value mismatch: ' + col)


def validate_sina(raw, hfq, decoded_rows, factor_rows, start, end):
    source = canonical(pd.DataFrame(decoded_rows), volume_in_shares=True)
    source = source[source.date.between(start, end)].reset_index(drop=True)
    raw = canonical(raw, volume_in_shares=True)
    hfq = canonical(hfq, volume_in_shares=True)
    expected_raw = source.copy()
    for col in ('open', 'close', 'high', 'low'):
        expected_raw[col] = expected_raw[col].round(2)
    same_values(raw, expected_raw)
    factors = pd.DataFrame(factor_rows, columns=['date', 'factor']).sort_values('date')
    aligned = pd.merge_asof(pd.DataFrame({'date': pd.to_datetime(source.date)}),
                            factors.assign(date=pd.to_datetime(factors.date)), on='date', direction='backward')
    if aligned.factor.isna().any():
        raise ValueError('Missing as-of adjustment factor; no backward fill')
    expected_hfq = source.copy()
    for col in ('open', 'close', 'high', 'low'):
        expected_hfq[col] = (expected_hfq[col] * aligned.factor).round(2)
    same_values(hfq, expected_hfq)
    bars = normalize_pair(raw, hfq, end)
    if not np.array_equal(raw.amount, hfq.amount):
        raise ValueError('Sina raw/hfq amount disagree')
    shares = bars.volume * 100
    amount_ok = bars.amount.between(bars.raw_low * (shares - 100).clip(lower=0) * .99,
                                    bars.raw_high * (shares + 100) * 1.01)
    if not (amount_ok & bars.amount.gt(0)).where(shares.gt(0), bars.amount.eq(0)).all():
        raise ValueError('Sina volume/amount unit mismatch')
    return bars


class SDKHTTP:
    """Instrumentation is confined to the disposable SDK worker process."""
    def __init__(self, directory, provider, symbol):
        self.directory, self.provider, self.symbol = Path(directory), provider, symbol
        self.count, self.rows, self.finished = 0, [], None

    def __enter__(self):
        self.original = requests.sessions.Session.request
        owner = self

        def request(session, method, url, **kwargs):
            host = urlparse(url).hostname
            if method.upper() != 'GET' or host not in HOSTS[owner.provider]:
                raise AccessRestricted('Unexpected SDK HTTP method/host')
            if owner.count >= LIMITS[owner.provider]:
                raise ValueError('Per-provider HTTP budget exhausted')
            if owner.finished is not None:
                time.sleep(max(0, .5 - (time.monotonic() - owner.finished)))
            owner.count += 1
            directory = owner.directory / f'{owner.count:02d}'
            directory.mkdir(parents=True, exist_ok=False)
            kwargs.update(timeout=(3, 5), allow_redirects=False)
            receipt = dict(sequence=owner.count, started_at=utcnow(), method=method, url=url,
                           params=kwargs.get('params'), retries=0, redirects_followed=0)
            write_json(directory / 'request.json', receipt)
            try:
                response = owner.original(session, method, url, **kwargs)
                body = response.content
                (directory / 'response.bin').write_bytes(body)
                receipt.update(http_status=response.status_code, response_sha256=sha(directory / 'response.bin'))
                if response.status_code in (301, 302, 303, 307, 308, 401, 403, 407, 429, 451):
                    raise AccessRestricted('Access restriction/redirect; no bypass')
                response.raise_for_status()
                if b'<html' in body[:1024].lower() or b'<!doctype html' in body[:1024].lower():
                    raise AccessRestricted('HTML verification response; no bypass')
                owner.rows.append(dict(url=url, params=kwargs.get('params'), body=body))
                if owner.provider == 'akshare_sina' and urlparse(url).path.endswith('/hfq.js'):
                    variable, safe = factor_payload(response.text, owner.symbol)
                    # The SDK uses eval here. Give it only a checked Python literal;
                    # preserve the original body above and never evaluate that body.
                    response._content = (variable + '=' + repr(safe) + '\n').encode()
                    response.encoding = 'utf-8'
                receipt['ok'] = True
                return response
            except Exception as error:
                receipt.update(ok=False, error_type=type(error).__name__, error=str(error)[:1000])
                raise
            finally:
                owner.finished = time.monotonic()
                receipt['finished_at'] = utcnow()
                write_json(directory / 'receipt.json', receipt)

        requests.sessions.Session.request = request
        return self

    def __exit__(self, *args):
        requests.sessions.Session.request = self.original


def worker(request_file):
    request = json.loads(Path(request_file).read_text())
    directory, provider = Path(request['directory']), request['provider']
    symbol, start, end = request['symbol'], request['start'], request['end']
    result = dict(provider=provider, symbol=symbol, started_at=utcnow(), ok=False)
    try:
        import akshare as ak
        with SDKHTTP(directory / 'http', provider, symbol) as http:
            if provider == 'akshare_eastmoney':
                raw = ak.stock_zh_a_hist(symbol=symbol[2:], start_date=start.replace('-', ''), end_date=end.replace('-', ''), adjust='', timeout=5)
                if raw.empty:
                    raise ValueError('Empty Eastmoney raw source')
                hfq = ak.stock_zh_a_hist(symbol=symbol[2:], start_date=start.replace('-', ''), end_date=end.replace('-', ''), adjust='hfq', timeout=5)
                payloads = []
                for row in http.rows:
                    payload = json.loads(row['body'])
                    if payload.get('data'):
                        payload['data']['klines'] = [','.join(k.split(',')[:11]) for k in payload['data']['klines']]
                    payloads.append(json.dumps(payload).encode())
                bars, facts = validate_pair(*payloads, symbol, start, end)
                sdk_bars = normalize_pair(raw, hfq, end)
                pd.testing.assert_frame_equal(bars, sdk_bars, check_dtype=False, check_exact=True)
                result['provider_name'] = facts['provider_name']
            elif provider == 'akshare_sina':
                raw = ak.stock_zh_a_daily(symbol=symbol, start_date=start.replace('-', ''), end_date=end.replace('-', ''), adjust='')
                if raw.empty:
                    raise ValueError('Empty Sina raw source')
                hfq = ak.stock_zh_a_daily(symbol=symbol, start_date=start.replace('-', ''), end_date=end.replace('-', ''), adjust='hfq')
                from akshare.stock import stock_zh_a_sina as module
                histories = [r for r in http.rows if '/hisdata_klc2/' in r['url']]
                if len(histories) != 2 or histories[0]['body'] != histories[1]['body']:
                    raise ValueError('Changed Sina encoded history between raw/hfq calls')
                match = re.fullmatch(r'\s*var\s+KLC_KL_' + re.escape(symbol) + r'\s*=\s*"([^"]+)"\s*;?\s*', histories[0]['body'].decode())
                if not match:
                    raise ValueError('Sina encoded stock identity mismatch')
                js = module.py_mini_racer.MiniRacer()
                try:
                    js.eval(module.hk_js_decode)
                    decoded = js.call('d', match[1])
                finally:
                    js.close()
                factors = [r for r in http.rows if urlparse(r['url']).path.endswith('/hfq.js')]
                _, factor = factor_payload(factors[0]['body'].decode(), symbol)
                bars = validate_sina(raw, hfq, decoded, factor['data'], start, end)
                result['provider_name'] = None  # This endpoint does not certify current risk names.
            else:
                raise ValueError('Provider not configured')
        path = directory / 'bars.parquet'
        bars.to_parquet(path, index=False, compression='zstd')
        result.update(ok=True, bars=str(path), bars_sha256=sha(path), rows=len(bars),
                      first=bars.date.iloc[0], last=bars.date.iloc[-1], volume_unit='hands_100_shares',
                      amount_unit='CNY_provider_reported', historical_st_complete=False, historical_pit_complete=False)
    except Exception as error:
        result.update(error_type=type(error).__name__, error=str(error)[:1000],
                      category='UNAVAILABLE' if isinstance(error, (requests.RequestException, AccessRestricted)) else 'INVALID_DATA')
    result['finished_at'] = utcnow()
    write_json(directory / 'result.json', result)


def bounded_wait(process, seconds):
    try:
        process.wait(timeout=seconds)
        return True
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=.5)
        return False


def run_provider(directory, provider, symbol, start, end):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    request = dict(directory=str(directory.resolve()), provider=provider, symbol=symbol, start=start, end=end)
    request_file = directory / 'worker_request.json'
    write_json(request_file, request)
    with (directory / 'worker.log').open('x') as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker', str(request_file)], stdout=log, stderr=log)
        finished = bounded_wait(process, DEADLINES[provider])
    if not finished:
        result = dict(provider=provider, symbol=symbol, ok=False, category='UNAVAILABLE',
                      error_type='HARD_DEADLINE', error='Provider process terminated before fallback', child_reaped=True)
        write_json(directory / 'deadline.json', result)
        return result
    path = directory / 'result.json'
    if not path.exists() or process.returncode != 0:
        return dict(provider=provider, symbol=symbol, ok=False, category='UNAVAILABLE', error_type='WORKER_EXIT')
    return json.loads(path.read_text())


class DataRouter:
    def __init__(self, directory, providers=PROVIDERS):
        if not providers or len(set(providers)) != len(providers) or any(p not in PROVIDERS for p in providers):
            raise ValueError('Only independent configured Eastmoney/Sina sources allowed')
        self.directory, self.providers = Path(directory), tuple(providers)
        self.unavailable = {}
        self.invalid_counts = {p: 0 for p in providers}

    def fetch(self, symbol, start, end):
        if not main_board(symbol) or start > end:
            raise ValueError('Invalid main-board identity/range')
        directory = self.directory / symbol
        directory.mkdir(parents=True, exist_ok=False)
        attempts, selected = [], None
        for provider in self.providers:
            if provider in self.unavailable:
                attempts.append(dict(provider=provider, skipped=True, reason=self.unavailable[provider]))
                continue
            result = run_provider(directory / provider, provider, symbol, start, end)
            attempts.append(result)
            if result['ok']:
                if sha(result['bars']) != result['bars_sha256']:
                    raise ValueError('Worker result fingerprint mismatch')
                selected = result
                self.invalid_counts[provider] = 0
                break
            if result['category'] == 'UNAVAILABLE':
                self.unavailable[provider] = result.get('error_type', 'UNAVAILABLE')
            else:
                self.invalid_counts[provider] += 1
                if self.invalid_counts[provider] >= 3:
                    self.unavailable[provider] = 'THREE_INVALID_PAIRS'
        receipt = dict(symbol=symbol, ok=selected is not None, selected_provider=selected['provider'] if selected else None,
                       attempts=attempts, unavailable_for_remainder_of_run=dict(self.unavailable),
                       whole_pair_from_one_provider=True, qualified_win_rate=None)
        write_json(directory / 'route.json', receipt)
        return selected, receipt


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--worker':
        raise SystemExit('Use DataRouter; internal worker requires --worker request.json')
    worker(sys.argv[2])
