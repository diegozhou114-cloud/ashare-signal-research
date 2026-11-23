"""Operational wrapper for v79 with the observed Sina factor JSON format.

The failed v79 implementation and its evidence remain immutable. Only worker
processes replace its factor parser; parent routing and old modules stay intact.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

import requests
from urllib.parse import urlparse

import asr_akshare_router_v79 as base
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_forward_v53 import main_board

FROZEN_FACTOR_PARSER = base.factor_payload


def factor_payload(text, symbol):
    assignment = re.match(r'\s*(?:var\s+)?([\w$]+)\s*=\s*', text)
    if not assignment or symbol not in assignment[1]:
        raise ValueError('Sina factor stock identity missing')
    value, end = json.JSONDecoder().raw_decode(text, assignment.end())
    if not re.fullmatch(r'\s*;?\s*(?:/\*[\s\S]*?\*/\s*)*', text[end:]):
        raise ValueError('Unexpected executable trailer after factor JSON')
    rows = value.get('data') if isinstance(value, dict) else None
    if not isinstance(rows, list):
        raise ValueError('Missing JSON factor records')
    normalized = []
    for row in rows:
        if isinstance(row, dict) and set(row) == {'d', 'f'}:
            normalized.append([row['d'], row['f']])
        elif isinstance(row, list) and len(row) == 2:
            normalized.append(row)
        else:
            raise ValueError('Unknown factor record schema')
    return FROZEN_FACTOR_PARSER(assignment[1] + '=' + repr(dict(data=normalized)), symbol)


def history_payload(text, symbol):
    assignment = re.match(r'\s*var\s+KLC_K2_' + re.escape(symbol) + r'\s*=\s*', text)
    if not assignment:
        raise ValueError('Sina encoded stock identity mismatch')
    value, end = json.JSONDecoder().raw_decode(text, assignment.end())
    if not isinstance(value, str) or not value or not re.fullmatch(r'\s*;?\s*(?:/\*[\s\S]*?\*/\s*)*', text[end:]):
        raise ValueError('Invalid encoded history or executable trailer')
    return value


def sina_worker(request_file):
    request = json.loads(Path(request_file).read_text())
    directory, symbol = Path(request['directory']), request['symbol']
    start, end = request['start'], request['end']
    result = dict(provider='akshare_sina', symbol=symbol, started_at=base.utcnow(), ok=False)
    try:
        import akshare as ak
        from akshare.stock import stock_zh_a_sina as module
        with base.SDKHTTP(directory / 'http', 'akshare_sina', symbol) as http:
            raw = ak.stock_zh_a_daily(symbol=symbol, start_date=start.replace('-', ''), end_date=end.replace('-', ''), adjust='')
            if raw.empty:
                raise ValueError('Empty Sina raw source')
            hfq = ak.stock_zh_a_daily(symbol=symbol, start_date=start.replace('-', ''), end_date=end.replace('-', ''), adjust='hfq')
        histories = [r for r in http.rows if '/hisdata_klc2/' in r['url']]
        if len(histories) != 2:
            raise ValueError('Missing Sina history responses')
        encoded = [history_payload(r['body'].decode(), symbol) for r in histories]
        if encoded[0] != encoded[1]:
            raise ValueError('Changed encoded prices between raw/hfq calls')
        js = module.py_mini_racer.MiniRacer()
        try:
            js.eval(module.hk_js_decode)
            decoded = js.call('d', encoded[0])
        finally:
            js.close()
        factors = [r for r in http.rows if urlparse(r['url']).path.endswith('/hfq.js')]
        if len(factors) != 1:
            raise ValueError('Missing/duplicate factor responses')
        _, parsed = factor_payload(factors[0]['body'].decode(), symbol)
        bars = base.validate_sina(raw, hfq, decoded, parsed['data'], start, end)
        path = directory / 'bars.parquet'
        bars.to_parquet(path, index=False, compression='zstd')
        result.update(ok=True, provider_name=None, bars=str(path), bars_sha256=sha(path),
                      rows=len(bars), first=bars.date.iloc[0], last=bars.date.iloc[-1],
                      volume_unit='hands_100_shares', amount_unit='CNY_provider_reported',
                      historical_st_complete=False, historical_pit_complete=False)
    except Exception as error:
        result.update(error_type=type(error).__name__, error=str(error)[:1000],
                      category='UNAVAILABLE' if isinstance(error, (requests.RequestException, base.AccessRestricted)) else 'INVALID_DATA')
    result['finished_at'] = base.utcnow()
    write_json(directory / 'result.json', result)


def worker(request_file):
    request = json.loads(Path(request_file).read_text())
    original_parser, original_http = base.factor_payload, requests.sessions.Session.request
    base.factor_payload = factor_payload
    replay = request.get('replay_http')
    if replay is not None:
        position = [0]
        def offline(session, method, url, **kwargs):
            if position[0] >= len(replay):
                raise ValueError('Offline replay exhausted; network prohibited')
            source = replay[position[0]]; position[0] += 1
            saved = json.loads(Path(source['request']).read_text())
            if method.lower() != saved['method'].lower() or url != saved['url'] or kwargs.get('params') != saved.get('params'):
                raise ValueError('Offline SDK request differs from captured source')
            if sha(source['response']) != source['sha256']:
                raise ValueError('Changed replay response')
            response = requests.Response()
            response.status_code = source['http_status']
            response._content = Path(source['response']).read_bytes()
            response.url, response.encoding = url, 'utf-8'
            return response
        requests.sessions.Session.request = offline
        write_json(Path(request['directory']) / 'source_mode.json', dict(offline_replay=True, new_http_requests=0, source_responses=replay))
    try:
        if request['provider'] == 'akshare_sina':
            sina_worker(request_file)
        else:
            base.worker(request_file)
    finally:
        base.factor_payload, requests.sessions.Session.request = original_parser, original_http


def run_provider(directory, provider, symbol, start, end, replay_http=None):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    request = dict(directory=str(directory.resolve()), provider=provider, symbol=symbol, start=start, end=end)
    if replay_http is not None:
        request['replay_http'] = replay_http
    request_file = directory / 'worker_request.json'
    write_json(request_file, request)
    with (directory / 'worker.log').open('x') as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker', str(request_file)], stdout=log, stderr=log)
        finished = base.bounded_wait(process, base.DEADLINES[provider])
    if not finished:
        result = dict(provider=provider, symbol=symbol, ok=False, category='UNAVAILABLE',
                      error_type='HARD_DEADLINE', error='Terminated and reaped before fallback', child_reaped=True)
        write_json(directory / 'deadline.json', result)
        return result
    path = directory / 'result.json'
    if not path.exists() or process.returncode != 0:
        return dict(provider=provider, symbol=symbol, ok=False, category='UNAVAILABLE', error_type='WORKER_EXIT')
    return json.loads(path.read_text())


class DataRouter(base.DataRouter):
    """Same routing policy, using the separately versioned compatible worker."""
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
        receipt = dict(symbol=symbol, ok=selected is not None,
                       selected_provider=selected['provider'] if selected else None,
                       attempts=attempts, unavailable_for_remainder_of_run=dict(self.unavailable),
                       whole_pair_from_one_provider=True, qualified_win_rate=None)
        write_json(directory / 'route.json', receipt)
        return selected, receipt


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        worker(sys.argv[2])
    else:
        parser = argparse.ArgumentParser(description='Fetch one raw/hfq pair through AKShare with automatic provider fallback.')
        parser.add_argument('--symbol', required=True)
        parser.add_argument('--start', required=True, help='YYYY-MM-DD')
        parser.add_argument('--end', required=True, help='YYYY-MM-DD')
        parser.add_argument('--output', required=True, help='New evidence directory; existing symbol directories are refused')
        args = parser.parse_args()
        selected, receipt = DataRouter(Path(args.output).resolve()).fetch(args.symbol, args.start, args.end)
        print(json.dumps(dict(selected=selected, route=receipt), ensure_ascii=False))
        raise SystemExit(0 if selected else 2)
