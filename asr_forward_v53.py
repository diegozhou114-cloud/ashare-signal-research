"""Prospective, same-input frozen-model capture; never reconstruct a past signal."""
import os
os.environ.setdefault('OMP_NUM_THREADS', '1')
os.environ.setdefault('OPENBLAS_NUM_THREADS', '1')

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time, timedelta, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import subprocess
import threading
from zoneinfo import ZoneInfo

import joblib
import numpy as np
import pandas as pd
import requests

from feature_engine import make_features

ROOT = Path(__file__).resolve().parent
SPEC = ROOT/'research/asr_v53_forward_capture.json'
LOCAL = ZoneInfo('Asia/Shanghai')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    with Path(path).open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


def current_session(day, now):
    if now.tzinfo is None:
        raise ValueError('Timezone required')
    local = now.astimezone(LOCAL)
    if local.date().isoformat() != day or local.weekday() >= 5 or local.time() < time(15, 10):
        raise ValueError('Only today after 15:10 Shanghai; no backfill or intraday signal')


def check_quote_clock(clocks, day, now):
    current_session(day, now)
    if set(clocks) != {'sh000300', 'sz000001'}:
        raise ValueError('Missing provider clocks')
    for value in clocks.values():
        stamp = datetime.strptime(value, '%Y%m%d%H%M%S').replace(tzinfo=LOCAL)
        if stamp.date().isoformat() != day or stamp.time() < time(15):
            raise ValueError('Stale or intraday provider session')
        if stamp > now.astimezone(LOCAL)+timedelta(seconds=5):
            raise ValueError('Future provider clock beyond five-second tolerance')


def main_board(symbol):
    return bool(re.fullmatch(r'(sh60[0135]\d{3}|sz00[0123]\d{3})', symbol))


def name_reason(name):
    name = re.sub(r'\s+', '', str(name)).upper()
    if not name or name in {'NAN', 'NONE'}:
        return 'UNKNOWN_NAME'
    if 'ST' in name or '退' in name:
        return 'RISK_OR_EXIT_NAME'
    if name.startswith(('N', 'C')):
        return 'NEW_LISTING_NAME'
    return None


class Receipts:
    """AKShare adapter with raw HTTP preservation, including failed requests."""
    def __init__(self, directory):
        self.directory = directory
        self.local = threading.local()
        self.original = requests.sessions.Session.request

    def __enter__(self):
        def request(session, method, url, **kwargs):
            kwargs['timeout'] = (5, 15)
            row = dict(method=method, url=url, params=kwargs.get('params'),
                       started_at=datetime.now(timezone.utc).isoformat())
            target = self.local.directory/f'http{len(self.local.rows)}.bin'
            try:
                response = self.original(session, method, url, **kwargs)
                with target.open('xb') as f:
                    f.write(response.content)
                row.update(file=str(target.relative_to(ROOT)), sha256=sha(target),
                           status=response.status_code, final_url=response.url,
                           http_date=response.headers.get('Date'))
                response.raise_for_status()
                return response
            except Exception as exc:
                row['error'] = type(exc).__name__+': '+str(exc)[:400]
                raise
            finally:
                row['finished_at'] = datetime.now(timezone.utc).isoformat()
                self.local.rows.append(row)
        requests.sessions.Session.request = request
        return self

    def __exit__(self, *args):
        requests.sessions.Session.request = self.original

    def call(self, name, function):
        directory = self.directory/name
        directory.mkdir(parents=True, exist_ok=False)
        self.local.directory, self.local.rows = directory, []
        try:
            return function()
        finally:
            write_json(directory/'receipts.json', self.local.rows)


def normalize_pair(raw, hfq, day):
    columns = {'日期': 'date', '开盘': 'open', '收盘': 'close', '最高': 'high',
               '最低': 'low', '成交量': 'volume', '成交额': 'amount'}
    frames = []
    for source in (raw, hfq):
        b = source.rename(columns=columns)[list(columns.values())].copy()
        b['date'] = pd.to_datetime(b.date).dt.strftime('%Y-%m-%d')
        if b.empty or b.date.duplicated().any() or not b.date.is_monotonic_increasing:
            raise ValueError('Empty, duplicate or unordered bars')
        if b.date.max() > day:
            raise ValueError('Future bars')
        for key in list(columns.values())[1:]:
            b[key] = pd.to_numeric(b[key], errors='raise')
        if not np.isfinite(b.iloc[:, 1:].to_numpy()).all():
            raise ValueError('Nonfinite OHLCV/amount')
        if (b[['open', 'close', 'high', 'low']] <= 0).any().any():
            raise ValueError('Nonpositive OHLC')
        if (b[['volume', 'amount']] < 0).any().any():
            raise ValueError('Negative volume/amount')
        if (b.high+0.011 < b[['open', 'close', 'low']].max(axis=1)).any() or (b.low-0.011 > b[['open', 'close']].min(axis=1)).any():
            raise ValueError('Invalid OHLC bounds')
        frames.append(b)
    raw, hfq = frames
    if not raw.date.equals(hfq.date) or not np.array_equal(raw.volume.to_numpy(), hfq.volume.to_numpy()):
        raise ValueError('Raw/hfq dates or volume disagree')
    b = hfq[['date', 'open', 'close', 'high', 'low']].copy()
    b['volume'], b['amount'] = raw.volume, raw.amount  # AKShare volume is hands, amount CNY.
    for key in ['open', 'close', 'high', 'low']:
        b['raw_'+key] = raw[key]
    return b


def feature_row(b, day):
    if b.date.iloc[-1] != day:
        return None, 'NO_SIGNAL_DAY_BAR_NOT_ASSUMED_SUSPENDED'
    if len(b) < 251:
        return None, 'UNDER_251_ROWS'
    if b.volume.iloc[-1] <= 0:
        return None, 'ZERO_SIGNAL_VOLUME'
    amount = float(b.amount.tail(20).mean())
    if amount < 30000000:
        return None, 'UNDER_30M_CNY_AVERAGE_AMOUNT'
    values = make_features(b).iloc[[-1]].astype('float32').reset_index(drop=True)
    return values, None


def score_same_input(features, bundles):
    if list(bundles['asr']['features']) != list(bundles['ridge']['features']):
        raise ValueError('Different model feature lists')
    columns = bundles['asr']['features']
    matrix = features[columns].astype('float32')
    result = {}
    for name, bundle in bundles.items():
        scores = np.asarray(bundle['model'].predict(matrix), dtype=float)
        if len(scores) != len(features) or not np.isfinite(scores).all():
            raise ValueError('Invalid model scores')
        result[name] = features[['date', 'symbol', 'turnover20']].assign(score=scores).sort_values(
            ['score', 'symbol'], ascending=[False, True]).reset_index(drop=True)
    return result


def frozen_spec():
    spec = json.loads(SPEC.read_text())
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(SPEC.relative_to(ROOT))], cwd=ROOT).decode().strip()
    for name, digest in spec['frozen_sha256'].items():
        path = ROOT/name
        if sha(path) != digest:
            raise ValueError('Changed frozen input: '+name)
        if not name.startswith('data_research/') and path.read_bytes() != subprocess.check_output(['git', 'show', commit+':'+name], cwd=ROOT):
            raise ValueError('Uncommitted implementation: '+name)
    if SPEC.read_bytes() != subprocess.check_output(['git', 'show', commit+':'+str(SPEC.relative_to(ROOT))], cwd=ROOT):
        raise ValueError('Uncommitted contract')
    for package, expected in spec['runtime'].items():
        if version(package) != expected:
            raise ValueError('Runtime mismatch: '+package)
    return spec, commit


def reserve(day):
    data = ROOT/'data_research/asr_v53/forward'/day
    pub = ROOT/'reports_v3/asr_v53/forward'/day
    if data.exists() or pub.exists():
        raise FileExistsError('Date already reserved, including failed attempts; no overwrite')
    data.mkdir(parents=True, exist_ok=False)
    pub.mkdir(parents=True, exist_ok=False)
    return data, pub


def run(day):
    import akshare as ak
    spec, commit = frozen_spec()
    current_session(day, datetime.now(timezone.utc))
    data, pub = reserve(day)
    started = datetime.now(timezone.utc).isoformat()
    summary = dict(phase='v53-prospective-frozen-model-signal-capture', signal_date=day,
        registration_commit=commit, spec_sha256=sha(SPEC), started_at=started,
        status='PAPER_ONLY_BLOCKED', capture_complete=False, qualified_win_rate=None,
        whole_history_net_metrics=None, model_retrained=False, parameter_search=False,
        new_market_replay=False, actual_broker_reconciled=False, strict_pit_qualified=False,
        source_change='AKShare/Eastmoney hfq OHLC replaces historical Sina factor construction',
        historical_accounts_modified=False, future_returns_observed=False)
    try:
        bundles = {name: joblib.load(ROOT/row['file']) for name, row in spec['models'].items()}
        if any(bundle['fold']['test_end'] >= day for bundle in bundles.values()):
            raise ValueError('Signal is not beyond frozen model test window')
        with Receipts(data/'http') as client:
            def quote():
                r = requests.get('https://qt.gtimg.cn/q=sh000300,sz000001')
                return {s: body.split('~')[30] for s, body in re.findall(r'v_(\w+)="([^"]*)"', r.content.decode('gbk')) if len(body.split('~')) > 30}
            clocks = client.call('quote_clock', quote)
            check_quote_clock(clocks, day, datetime.now(timezone.utc))
            summary['provider_clocks'] = clocks
            def benchmark():
                response = requests.get('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',
                    params={'param': 'sh000300,day,,,320,hfq'})
                return response.json()['data']['sh000300']['day']
            calendar = client.call('benchmark', benchmark)
            if not calendar or calendar[-1][0] != day:
                raise ValueError('Benchmark session is stale')
            write_json(data/'benchmark.json', calendar)
            sh = client.call('listed_sh', lambda: ak.stock_info_sh_name_code(symbol='主板A股'))
            sz = client.call('listed_sz', lambda: ak.stock_info_sz_name_code(symbol='A股列表'))
            if len(sh) < 1000 or len(sz) < 1000:
                raise ValueError('Unexpectedly short exchange list')
            for exchange, frame in [('sh', sh), ('sz', sz)]:
                frame.to_csv(data/('listed_'+exchange+'.csv'), index=False)
            receipt = json.loads((data/'http/listed_sh/receipts.json').read_text())
            sh_raw = json.loads((ROOT/receipt[0]['file']).read_text())
            if int(sh_raw['pageHelp']['total']) != len(sh):
                raise ValueError('SSE pagination incomplete')
            listed = []
            for exchange, frame, code, name, date in [('sh', sh, '证券代码', '证券简称', '上市日期'), ('sz', sz, 'A股代码', 'A股简称', 'A股上市日期')]:
                for row in frame.to_dict('records'):
                    symbol = exchange+str(row[code]).zfill(6)
                    reason = 'OUTSIDE_MAIN_BOARD' if not main_board(symbol) else name_reason(row[name])
                    if not reason and (pd.isna(row[date]) or pd.Timestamp(row[date]) > pd.Timestamp(day)):
                        reason = 'UNKNOWN_OR_FUTURE_LIST_DATE'
                    listed.append(dict(symbol=symbol, name=str(row[name]), reason=reason))
            if len({r['symbol'] for r in listed}) != len(listed):
                raise ValueError('Duplicate listing identity')
            listed.sort(key=lambda r: r['symbol'])
            write_json(data/'universe.json', listed)
            write_json(pub/'universe.json', listed)
            candidates = [r for r in listed if r['reason'] is None]
            summary.update(listed_rows=len(listed), main_board_rows=sum(main_board(r['symbol']) for r in listed),
                           name_eligible_requested=len(candidates), names_only_not_complete_risk_evidence=True)

            def collect(row):
                symbol = row['symbol']
                errors = []
                for attempt in range(1, spec['attempts_per_symbol']+1):
                    try:
                        def history(adjust):
                            return ak.stock_zh_a_hist(symbol=symbol[2:], period='daily',
                                start_date=spec['history_start'].replace('-', ''), end_date=day.replace('-', ''), adjust=adjust)
                        raw = client.call(f'{symbol}/attempt{attempt}/raw', lambda: history(''))
                        hfq = client.call(f'{symbol}/attempt{attempt}/hfq', lambda: history('hfq'))
                        if raw.empty or hfq.empty:
                            raise ValueError('EMPTY_PROVIDER_RESPONSE_NOT_COVERAGE')
                        for frame in (raw, hfq):
                            if set(frame['股票代码'].astype(str).str.zfill(6)) != {symbol[2:]}:
                                raise ValueError('Provider identity mismatch')
                        b = normalize_pair(raw, hfq, day)
                        target = data/'bars'/(symbol+'.parquet')
                        b.to_parquet(target, index=False)
                        values, reason = feature_row(b, day)
                        record = dict(symbol=symbol, ok=True, rows=len(b), last_date=b.date.iloc[-1],
                            bars_file=str(target.relative_to(ROOT)), bars_sha256=sha(target),
                            eligible=reason is None, reason=reason, errors=errors, attempt=attempt)
                        if values is not None:
                            values['symbol'], values['date'] = symbol, day
                            values['turnover20'] = float(b.amount.tail(20).mean())
                        return record, values
                    except Exception as exc:
                        errors.append(dict(attempt=attempt, error=type(exc).__name__+': '+str(exc)[:500]))
                return dict(symbol=symbol, ok=False, eligible=False, reason='SOURCE_OR_SCHEMA_FAILURE', errors=errors), None

            (data/'bars').mkdir()
            records, features = [], []
            with (data/'outcomes.jsonl').open('x') as ledger, ThreadPoolExecutor(max_workers=spec['workers']) as executor:
                futures = [executor.submit(collect, row) for row in candidates]
                for future in as_completed(futures):
                    record, values = future.result()
                    records.append(record)
                    ledger.write(json.dumps(record, ensure_ascii=False)+'\n'); ledger.flush()
                    if values is not None:
                        features.append(values)
                    if len(records) % 100 == 0 or len(records) == len(candidates):
                        print('COLLECT', len(records), '/', len(candidates), 'failed', sum(not r['ok'] for r in records), 'eligible', len(features), flush=True)
        records.sort(key=lambda r: r['symbol'])
        write_json(pub/'outcomes.json', records)
        summary.update(attempted=len(records), source_success=sum(r['ok'] for r in records),
                       source_failed=sum(not r['ok'] for r in records), feature_eligible=len(features))
        if len(records) != len(candidates) or summary['source_failed']:
            raise ValueError('Incomplete source collection; no full-pool signal published')
        if not features:
            raise ValueError('No eligible common features')
        current_session(day, datetime.now(timezone.utc))
        matrix = pd.concat(features, ignore_index=True).sort_values('symbol').reset_index(drop=True)
        matrix.to_parquet(data/'features.parquet', index=False)
        rankings = score_same_input(matrix, bundles)
        common = dict(file=str((data/'features.parquet').relative_to(ROOT)), sha256=sha(data/'features.parquet'),
                      candidates=len(matrix), symbol_sha256=hashlib.sha256(('\n'.join(matrix.symbol)+'\n').encode()).hexdigest())
        summary['common_input'] = common
        summary['rankings'] = {}
        for name, ranking in rankings.items():
            target = pub/(name+'_ranking.csv')
            ranking.to_csv(target, index=False)
            ranking.head(spec['top_k']).to_csv(pub/(name+'_top20.csv'), index=False)
            summary['rankings'][name] = dict(file=str(target.relative_to(ROOT)), sha256=sha(target),
                candidates=len(ranking), common_input_sha256=common['sha256'], model_sha256=sha(ROOT/spec['models'][name]['file']))
        summary.update(capture_complete=True, capture_scope='ALL_RETURNED_EXCHANGE_LIST_CANDIDATES_ATTEMPTED_SAME_INPUT_SIGNALS_ONLY')
    except Exception as exc:
        summary['failure'] = type(exc).__name__+': '+str(exc)[:900]
        print('CAPTURE_BLOCKED', summary['failure'], flush=True)
    finally:
        summary['finished_at'] = datetime.now(timezone.utc).isoformat()
        files = sorted(p for p in data.rglob('*') if p.is_file())+sorted(p for p in pub.rglob('*') if p.is_file())
        summary['evidence_sha256'] = {str(p.relative_to(ROOT)): sha(p) for p in files}
        write_json(pub/'capture.json', summary)
    print('CAPTURE_COMPLETE', summary['capture_complete'], flush=True)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--date', default=datetime.now(LOCAL).date().isoformat())
    args = parser.parse_args()
    raise SystemExit(0 if run(args.date)['capture_complete'] else 2)
