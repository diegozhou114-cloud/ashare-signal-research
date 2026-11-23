"""Bounded AKShare Sina factor collection for the ASR training convention.

Raw-price failover is separate from adjustment convention: ASR was trained on
raw OHLC times unrounded Sina factors, rather than vendor-specific hfq bars.
"""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import threading
import time

import pandas as pd
import numpy as np
import requests

import asr_akshare_router_v79 as base
from asr_akshare_router_live import factor_payload
from asr_eastmoney_pairs_v78 import ROOT, sha, utcnow, write_json
from asr_forward_v53 import current_session


def normalize_factor_response(text, symbol, sdk_frame=None):
    _, payload = factor_payload(text, symbol)
    frame = pd.DataFrame(payload['data'], columns=['date', 'factor'])
    if sdk_frame is not None:
        sdk_dates = pd.to_datetime(sdk_frame.date).dt.strftime('%Y-%m-%d').tolist()
        if sdk_dates != frame.date.tolist() or sdk_frame.hfq_factor.astype(float).tolist() != frame.factor.tolist():
            raise ValueError('AKShare factor values differ from raw source')
    return frame.sort_values('date').reset_index(drop=True)


def canonical_bars(source_bars, factors, end):
    """Exact training-price formula, preserving actual raw volume and amount."""
    bars = source_bars.copy()
    if bars.empty or bars.date.duplicated().any() or not bars.date.is_monotonic_increasing or bars.date.max() > end:
        raise ValueError('Invalid raw dates for canonical adjustment')
    factors = factors.copy()
    if factors.empty or factors.date.duplicated().any():
        raise ValueError('Missing/duplicate factor dates')
    factors['factor'] = pd.to_numeric(factors.factor, errors='raise')
    if not np.isfinite(factors.factor).all() or factors.factor.le(0).any():
        raise ValueError('Nonfinite/nonpositive factors')
    factors['date'] = pd.to_datetime(factors.date)
    aligned = pd.merge_asof(pd.DataFrame({'date':pd.to_datetime(bars.date)}),
                            factors.sort_values('date'), on='date', direction='backward')
    if aligned.factor.isna().any():
        raise ValueError('Uncovered as-of factor; never backward-fill')
    bars['adjust_factor'] = aligned.factor.to_numpy()
    for column in ('open', 'close', 'high', 'low'):
        raw = pd.to_numeric(bars['raw_' + column], errors='raise')
        if not np.isfinite(raw).all() or raw.le(0).any():
            raise ValueError('Invalid raw prices')
        bars[column] = raw * bars.adjust_factor
    return bars


def factor_worker(request_file):
    request = json.loads(Path(request_file).read_text())
    directory, symbol = Path(request['directory']), request['symbol']
    result = dict(symbol=symbol, ok=False, started_at=utcnow())
    original = base.factor_payload
    base.factor_payload = factor_payload
    try:
        import akshare as ak
        with base.SDKHTTP(directory / 'http', 'akshare_sina', symbol) as http:
            sdk_frame = ak.stock_zh_a_daily(symbol=symbol, adjust='hfq-factor')
        if len(http.rows) != 1:
            raise ValueError('Exactly one factor HTTP request expected')
        frame = normalize_factor_response(http.rows[0]['body'].decode(), symbol, sdk_frame)
        path = directory / 'factors.parquet'
        frame.to_parquet(path, index=False)
        result.update(ok=True, factors=str(path), factors_sha256=sha(path), rows=len(frame),
                      source_response=str(directory / 'http/01/response.bin'),
                      source_response_sha256=sha(directory / 'http/01/response.bin'))
    except Exception as error:
        result.update(error_type=type(error).__name__, error=str(error)[:1000])
    finally:
        base.factor_payload = original
    result['finished_at'] = utcnow()
    write_json(directory / 'result.json', result)


def collect_one(directory, symbol):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    request_file = directory / 'worker_request.json'
    write_json(request_file, dict(directory=str(directory.resolve()), symbol=symbol))
    with (directory / 'worker.log').open('x') as log:
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--worker', str(request_file)], stdout=log, stderr=log)
        completed = base.bounded_wait(process, 10)
    if not completed:
        result = dict(symbol=symbol, ok=False, error_type='HARD_DEADLINE', child_reaped=True)
        write_json(directory / 'deadline.json', result)
        return result
    result_path = directory / 'result.json'
    if not result_path.exists() or process.returncode != 0:
        return dict(symbol=symbol, ok=False, error_type='WORKER_EXIT')
    return json.loads(result_path.read_text())


def run(spec_file):
    spec = json.loads((ROOT / spec_file).read_text())
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    assert subprocess.check_output(['git', 'show', commit + ':' + spec_file], cwd=ROOT) == (ROOT / spec_file).read_bytes()
    for file, digest in spec['frozen_sha256'].items():
        assert sha(ROOT / file) == digest, file
    current_session(spec['end'], datetime.now(timezone.utc))
    universe = sorted((r['symbol'] for r in json.loads((ROOT / spec['universe']).read_text()) if r['reason'] is None))
    assert len(universe) == 3052 and spec['maximum_new_requests'] == 3048
    assert spec['workers'] == 2 and spec['minimum_dispatch_gap_seconds'] == .5
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False); public.mkdir(parents=True, exist_ok=False)
    records, failures, halt, started_at = {}, 0, None, utcnow()
    for symbol, source in spec['cached_factor_responses'].items():
        assert sha(ROOT / source['file']) == source['sha256']
        frame = normalize_factor_response((ROOT / source['file']).read_text(), symbol)
        target = directory / symbol
        target.mkdir()
        path = target / 'factors.parquet'; frame.to_parquet(path, index=False)
        record = dict(symbol=symbol, ok=True, cached=True, factors=str(path.resolve()), factors_sha256=sha(path),
                      rows=len(frame), source_response=source['file'], source_response_sha256=source['sha256'])
        write_json(target / 'cached.json', record); records[symbol] = record
    identities = iter(s for s in universe if s not in records)
    dispatch_lock, last_dispatch, stop_event = threading.Lock(), [None], threading.Event()

    def task(symbol):
        with dispatch_lock:
            if last_dispatch[0] is not None:
                time.sleep(max(0, .5 - (time.monotonic() - last_dispatch[0])))
            if stop_event.is_set():
                return dict(symbol=symbol, ok=False, cached=False, skipped=True, error_type='STOP_ALREADY_LATCHED')
            last_dispatch[0] = time.monotonic()
            stamp = utcnow()
        result = collect_one(directory / symbol, symbol)
        result.update(cached=False, dispatched_at=stamp)
        return result

    def add_next(executor, pending):
        symbol = next(identities, None)
        if symbol is not None:
            pending[executor.submit(task, symbol)] = symbol

    with ThreadPoolExecutor(max_workers=2) as executor:
        pending = {}
        add_next(executor, pending); add_next(executor, pending)
        while pending:
            completed, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                symbol = pending.pop(future)
                result = future.result()
                records[symbol] = result
                if result['ok']:
                    failures = 0
                else:
                    failures += 1
                    if result.get('error_type') == 'AccessRestricted':
                        halt = 'ACCESS_RESTRICTION_STOP'
                    elif failures >= 3:
                        halt = 'THREE_CONSECUTIVE_COMPLETED_FAILURES'
                    if halt:
                        stop_event.set()
                if len(records) % 50 == 0 or not result['ok']:
                    print(json.dumps(dict(completed=len(records), valid=sum(r['ok'] for r in records.values()),
                                         last_symbol=symbol, error=result.get('error')), ensure_ascii=False), flush=True)
            if not halt:
                while len(pending) < 2:
                    before = len(pending); add_next(executor, pending)
                    if len(pending) == before:
                        break
    sorted_records = [records[s] for s in universe if s in records]
    attempts = len(list(directory.rglob('http/*/request.json')))
    assert attempts <= 3048
    summary = dict(phase='v79-sina-unrounded-factor-fixed3052-collection',
                   registration_commit=commit, spec_sha256=sha(ROOT / spec_file), started_at=started_at, finished_at=utcnow(),
                   requested=3052, attempted=len(records), valid=sum(r['ok'] for r in sorted_records),
                   cached=4, new_http_requests=attempts, source_complete=len(records)==3052 and all(r['ok'] for r in sorted_records),
                   halted_reason=halt, records=sorted_records, unattempted_symbols=[s for s in universe if s not in records],
                   raw_receipts_sha256={str(p.relative_to(directory)):sha(p) for p in sorted(directory.rglob('*')) if p.is_file()},
                   canonical_adjustment='raw_OHLC_times_asof_unrounded_Sina_hfq_factor',
                   new_training_runs=0,new_account_replays=0,qualified_win_rate=None)
    write_json(public / 'summary.json', summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in ('records','raw_receipts_sha256','unattempted_symbols')}, ensure_ascii=False))
    return summary


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--worker':
        factor_worker(sys.argv[2])
    else:
        run(sys.argv[1])
