"""Bounded current exchange/risk snapshots and benchmark source failover.

This module collects context only. It never fits, ranks, or evaluates a model.
"""
from datetime import datetime, time as daytime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_forward_v53 import current_session, main_board, name_reason
from asr_akshare_router_v79 import bounded_wait
from asr_source_guard_v54 import response_block_reason

LOCAL = ZoneInfo('Asia/Shanghai')
JOBS = {
    'sse': ('query.sse.com.cn', 1, 15),
    'szse': ('www.szse.cn', 1, 20),
    'risk': ('40.push2.eastmoney.com', 5, 20),
    'benchmark_eastmoney': ('push2his.eastmoney.com', 1, 12),
    'benchmark_sina': ('finance.sina.com.cn', 1, 15),
    'clocks': ('hq.sinajs.cn', 1, 12),
}


class ContextHTTP:
    def __init__(self, directory, host, maximum):
        self.directory, self.host, self.maximum = Path(directory), host, maximum
        self.rows, self.last_finish = [], None

    def __enter__(self):
        self.original = requests.sessions.Session.request

        def request(session, method, url, **kwargs):
            if method.lower() != 'get' or urlparse(url).scheme != 'https' or urlparse(url).hostname != self.host:
                raise ValueError('Unregistered context endpoint')
            if len(self.rows) >= self.maximum:
                raise ValueError('Context request cap exceeded')
            if self.last_finish is not None:
                time.sleep(max(0, .5-(time.monotonic()-self.last_finish)))
            directory = self.directory / f'{len(self.rows)+1:02d}'
            directory.mkdir(parents=True, exist_ok=False)
            row = dict(url=url, method=method, params=kwargs.get('params'),
                       started_at=datetime.now(timezone.utc).isoformat(), retries=0, redirects_followed=0)
            write_json(directory / 'request.json', row)
            self.rows.append(row)
            try:
                kwargs.update(timeout=(3, 5), allow_redirects=False)
                response = self.original(session, method, url, **kwargs)
                (directory / 'response.bin').write_bytes(response.content)
                row.update(http_status=response.status_code, response_sha256=sha(directory / 'response.bin'),
                           http_date=response.headers.get('Date'))
                reason = response_block_reason(response.status_code, response.content)
                if reason:
                    raise ValueError('ACCESS_RESTRICTED: '+reason)
                response.raise_for_status()
                if 300 <= response.status_code < 400:
                    raise ValueError('Redirect refused')
                row['ok'] = True
                return response
            except Exception as error:
                row.update(ok=False, error_type=type(error).__name__, error=str(error)[:500])
                raise
            finally:
                self.last_finish = time.monotonic()
                row['finished_at'] = datetime.now(timezone.utc).isoformat()
                write_json(directory / 'receipt.json', row)

        requests.sessions.Session.request = request
        return self

    def __exit__(self, *args):
        requests.sessions.Session.request = self.original


def roster_rows(frame, market, day):
    if market == 'sse':
        code, name, listing = '证券代码', '证券简称', '上市日期'
        board = pd.Series('主板', index=frame.index)
    else:
        code, name, listing = 'A股代码', 'A股简称', 'A股上市日期'
        board = frame['板块']
        if not board.isin(['主板', '创业板']).all():
            raise ValueError('Unknown exchange board')
    if frame.empty or frame[[code, name, listing]].isna().any().any():
        raise ValueError('Empty roster or unknown identity/name/listing date')
    dates = pd.to_datetime(frame[listing], errors='raise').dt.strftime('%Y-%m-%d')
    if not dates.le(day).all():
        raise ValueError('Future listing in current roster')
    if not frame[code].astype(str).str.fullmatch(r'\d{6}').all():
        raise ValueError('Invalid stock code')
    result = []
    for index in frame.index:
        symbol = ('sh' if market == 'sse' else 'sz')+str(frame.at[index, code])
        is_main = board.at[index] == '主板'
        if is_main != main_board(symbol):
            raise ValueError('Exchange board disagrees with identity: '+symbol)
        reason = name_reason(frame.at[index, name]) if is_main else 'EXCLUDED_BOARD'
        result.append(dict(symbol=symbol, name=str(frame.at[index, name]), exchange=market,
                           board=str(board.at[index]), listing_date=dates.at[index], reason=reason))
    if len({r['symbol'] for r in result}) != len(result):
        raise ValueError('Duplicate exchange identity')
    return result


def risk_page(payload, page, size, total=None):
    if payload.get('rc') != 0 or not isinstance(payload.get('data'), dict):
        raise ValueError('Invalid risk-list response')
    data = payload['data']
    count = data['total']
    if not isinstance(count, int) or count <= 0 or (total is not None and count != total):
        raise ValueError('Changed or invalid risk-list total')
    rows = data['diff']
    if isinstance(rows, dict):
        rows = list(rows.values())
    if len(rows) != min(size, max(0, count-(page-1)*size)):
        raise ValueError('Incomplete risk-list page')
    output = []
    for row in rows:
        if row['f13'] not in (0, 1) or not re.fullmatch(r'\d{6}', row['f12']):
            raise ValueError('Unknown risk identity')
        if name_reason(row['f14']) != 'RISK_OR_EXIT_NAME':
            raise ValueError('Risk-list name disagrees with risk classification')
        output.append(dict(symbol=('sh' if row['f13'] == 1 else 'sz')+row['f12'], name=row['f14']))
    return count, output


def normalize_benchmark(frame, day):
    frame = frame.copy()
    frame['date'] = pd.to_datetime(frame.date, errors='raise').dt.strftime('%Y-%m-%d')
    frame = frame[frame.date.between('2025-01-01', day)].reset_index(drop=True)
    if frame.empty or frame.date.duplicated().any() or not frame.date.is_monotonic_increasing:
        raise ValueError('Invalid benchmark calendar')
    if frame.date.iloc[-1] != day or not pd.to_datetime(frame.date).dt.dayofweek.lt(5).all():
        raise ValueError('Stale or weekend benchmark')
    for col in ['open', 'close', 'high', 'low']:
        frame[col] = pd.to_numeric(frame[col], errors='raise')
        if not np.isfinite(frame[col]).all() or not frame[col].gt(0).all():
            raise ValueError('Invalid benchmark price')
    if not frame.high.ge(frame[['open', 'close', 'low']].max(axis=1)-.011).all():
        raise ValueError('Invalid benchmark high')
    if not frame.low.le(frame[['open', 'close']].min(axis=1)+.011).all():
        raise ValueError('Invalid benchmark low')
    return frame


def quote_clocks(text, day, now):
    current_session(day, now)
    records = re.findall(r'var\s+hq_str_(sh000300|sz399001)="([^"\r\n]*)";', text)
    if len(records) != 2 or {r[0] for r in records} != {'sh000300', 'sz399001'}:
        raise ValueError('Missing or duplicate index quote clocks')
    result = {}
    for symbol, body in records:
        cells = body.split(',')
        if len(cells) < 32:
            raise ValueError('Unknown full quote schema')
        stamp = datetime.fromisoformat(cells[30]+'T'+cells[31]).replace(tzinfo=LOCAL)
        if stamp.date().isoformat() != day or stamp.time() < daytime(15):
            raise ValueError('Stale/intraday quote clock')
        if stamp > now.astimezone(LOCAL)+timedelta(seconds=5):
            raise ValueError('Future quote clock')
        result[symbol] = stamp.isoformat()
    return result


def worker(request_file):
    request = json.loads(Path(request_file).read_text())
    job, directory, day = request['job'], Path(request['directory']), request['day']
    result = dict(job=job, ok=False, started_at=datetime.now(timezone.utc).isoformat())
    try:
        import akshare as ak
        host, maximum, _ = JOBS[job]
        with ContextHTTP(directory / 'http', host, maximum) as http:
            if job in ('sse', 'szse'):
                frame = ak.stock_info_sh_name_code('主板A股') if job == 'sse' else ak.stock_info_sz_name_code('A股列表')
                if job == 'sse':
                    payload = json.loads((directory / 'http/01/response.bin').read_bytes())
                    if int(payload['pageHelp']['total']) != len(payload['result']) or len(frame) != len(payload['result']):
                        raise ValueError('SSE pagination incomplete')
                rows = roster_rows(frame, job, day)
                write_json(directory / 'roster.json', rows)
                result.update(rows=len(rows), main_board_rows=sum(r['board'] == '主板' for r in rows),
                              roster=str(directory / 'roster.json'), roster_sha256=sha(directory / 'roster.json'))
            elif job == 'risk':
                rows, total = [], None
                for page in range(1, maximum+1):
                    response = requests.get('https://40.push2.eastmoney.com/api/qt/clist/get', params=dict(
                        pn=str(page), pz='100', po='1', np='1', fltt='2', invt='2', fid='f12',
                        fs='m:0 f:4,m:1 f:4', fields='f12,f13,f14', ut='bd1d9ddb04089700cf9c27f6f7426281'))
                    total, one = risk_page(response.json(), page, 100, total)
                    if math.ceil(total/100) > maximum:
                        raise ValueError('Risk list exceeds registered page cap')
                    rows.extend(one)
                    if len(rows) == total:
                        break
                if len(rows) != total or len({r['symbol'] for r in rows}) != total:
                    raise ValueError('Incomplete/duplicate risk identities')
                write_json(directory / 'risk.json', rows)
                result.update(rows=len(rows), risk=str(directory / 'risk.json'), risk_sha256=sha(directory / 'risk.json'))
            elif job.startswith('benchmark_'):
                frame = (ak.stock_zh_index_daily_em('sh000300', '20250101', day.replace('-', ''))
                         if job.endswith('eastmoney') else ak.stock_zh_index_daily('sh000300'))
                frame = normalize_benchmark(frame, day)
                frame.to_parquet(directory / 'benchmark.parquet', index=False)
                result.update(rows=len(frame), first=frame.date.iloc[0], last=frame.date.iloc[-1],
                              benchmark=str(directory / 'benchmark.parquet'), benchmark_sha256=sha(directory / 'benchmark.parquet'))
            else:
                response = requests.get('https://hq.sinajs.cn/list=sh000300,sz399001', headers={'Referer':'https://finance.sina.com.cn/'})
                result['clocks'] = quote_clocks(response.content.decode('gb18030'), day, datetime.now(timezone.utc))
        result.update(ok=True, http_requests=len(http.rows))
    except Exception as error:
        result.update(error_type=type(error).__name__, error=str(error)[:1000])
    result['finished_at'] = datetime.now(timezone.utc).isoformat()
    write_json(directory / 'result.json', result)


def run_job(directory, job, day):
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=False)
    request = directory / 'request.json'
    write_json(request, dict(job=job, day=day, directory=str(directory)))
    with (directory / 'worker.log').open('x') as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker', str(request)], stdout=log, stderr=log)
        finished = bounded_wait(process, JOBS[job][2])
    if not finished:
        result = dict(job=job, ok=False, error_type='HARD_DEADLINE', child_reaped=True,
                      finished_at=datetime.now(timezone.utc).isoformat())
        write_json(directory / 'deadline.json', result)
        return result
    if process.returncode != 0 or not (directory / 'result.json').exists():
        return dict(job=job, ok=False, error_type='WORKER_EXIT')
    return json.loads((directory / 'result.json').read_text())


def run(protocol):
    spec = json.loads((ROOT / protocol).read_text())
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git', 'show', commit+':'+protocol], cwd=ROOT) != (ROOT / protocol).read_bytes():
        raise ValueError('Context protocol must be committed')
    for path, digest in spec['frozen_sha256'].items():
        if sha(ROOT / path) != digest:
            raise ValueError('Changed frozen context input: '+path)
    current_session(spec['day'], datetime.now(timezone.utc))
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    results = []
    for job in ['sse', 'szse', 'risk', 'benchmark_eastmoney', 'clocks']:
        result = run_job(directory / job, job, spec['day'])
        results.append(result)
        print(json.dumps(result, ensure_ascii=False), flush=True)
        if job == 'benchmark_eastmoney' and not result['ok']:
            backup = run_job(directory / 'benchmark_sina', 'benchmark_sina', spec['day'])
            results.append(backup)
            print(json.dumps(backup, ensure_ascii=False), flush=True)
    attempts = len(list(directory.rglob('http/*/request.json')))
    assert attempts <= spec['maximum_http_requests'] == 10
    output = dict(phase='v80-current-exchange-risk-and-benchmark-context', registration_commit=commit,
                  spec_sha256=sha(ROOT / protocol), day=spec['day'], finished_at=datetime.now(timezone.utc).isoformat(),
                  results=results, actual_http_requests=attempts, new_training_runs=0, new_account_replays=0,
                  new_full_pool_signal_days=0, qualified_win_rate=None,
                  source_files_sha256={str(p.relative_to(directory)):sha(p) for p in sorted(directory.rglob('*')) if p.is_file()})
    write_json(public / 'summary.json', output)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        worker(sys.argv[2])
    else:
        run(sys.argv[1])
