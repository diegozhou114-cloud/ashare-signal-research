"""AKShare's three providers with a bounded BaoStock fallback for raw history."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

import numpy as np
import pandas as pd

from asr_akshare_router_v79 import bounded_wait
from asr_eastmoney_pairs_v78 import sha, utcnow, write_json
from asr_forward_baostock_v54 import query
from asr_market_data_v111 import coverage
from asr_market_data_v145 import ASRDataClient as ThreeSourceClient, DataRouter as ThreeSourceRouter

BAOSTOCK = 'baostock_raw'


def normalize(raw, start, end):
    dates = pd.to_datetime(raw.date, format='%Y-%m-%d', errors='raise')
    if (dates.dt.strftime('%Y-%m-%d').ne(raw.date).any() or not dates.is_unique
            or not dates.is_monotonic_increasing or not raw.date.between(start, end).all()):
        raise ValueError('Invalid BaoStock history dates')
    if not raw.tradestatus.isin(['0', '1']).all() or not raw.isST.isin(['0', '1']).all():
        raise ValueError('Unknown BaoStock trade or risk flag')
    rows = raw.loc[raw.tradestatus.eq('1'), ['date', 'open', 'close', 'high', 'low', 'volume', 'amount']]
    rows = rows.rename(columns={k: 'raw_' + k for k in ('open', 'close', 'high', 'low')}).reset_index(drop=True)
    columns = ['raw_open', 'raw_close', 'raw_high', 'raw_low']
    rows[columns + ['volume', 'amount']] = rows[columns + ['volume', 'amount']].apply(pd.to_numeric, errors='raise')
    prices = rows[columns]
    if (rows.empty or not np.isfinite(rows[columns + ['volume', 'amount']]).all().all()
            or not prices.gt(0).all().all() or not rows.volume.gt(0).all() or not rows.amount.gt(0).all()
            or not rows.raw_high.ge(prices.max(axis=1)).all() or not rows.raw_low.le(prices.min(axis=1)).all()
            or not rows.amount.between(rows.raw_low * rows.volume - .05, rows.raw_high * rows.volume + .05).all()):
        raise ValueError('Invalid BaoStock price, volume, or turnover units')
    rows.volume /= 100
    return rows


def worker(request_path):
    import baostock

    request = json.loads(request_path.read_text())
    directory = request_path.parent
    symbol, start, end = (request[key] for key in ('symbol', 'start', 'end'))
    socket.setdefaulttimeout(5)
    result = dict(provider=BAOSTOCK, symbol=symbol, ok=False, started_at=utcnow())
    logged_in = False
    try:
        session = baostock.login()
        write_json(directory / 'login.json', dict(error_code=session.error_code, error_message=session.error_msg))
        if session.error_code != '0':
            raise ConnectionError(session.error_msg)
        logged_in = True
        bars = normalize(query(baostock, symbol, '3', start, end, directory / 'raw.json'), start, end)
        table = directory / 'bars.parquet'
        bars.to_parquet(table, index=False)
        result.update(ok=True, provider_name=None, bars=str(table), bars_sha256=sha(table), rows=len(bars))
    except (OSError, ValueError) as error:
        raw_path = directory / 'raw.json'
        vendor_error = json.loads(raw_path.read_text()).get('error_code') if raw_path.exists() else None
        result.update(category='UNAVAILABLE' if isinstance(error, OSError) or vendor_error not in (None, '0')
                      else 'INVALID_DATA', error_type=type(error).__name__, error=str(error)[:800])
    finally:
        if logged_in:
            baostock.logout()
    result['finished_at'] = utcnow()
    write_json(directory / 'result.json', result)


def collect(directory, symbol, start, end):
    directory.mkdir()
    request = directory / 'worker_request.json'
    write_json(request, dict(symbol=symbol, start=start, end=end, adjustflag='3'))
    with (directory / 'worker.log').open('x') as log:
        process = subprocess.Popen([sys.executable, __file__, '--worker', str(request)], stdout=log, stderr=log)
        finished = bounded_wait(process, 12)
    path = directory / 'result.json'
    if finished and process.returncode == 0 and path.exists():
        return json.loads(path.read_text())
    error = 'WORKER_EXIT' if finished else 'HARD_DEADLINE'
    result = dict(provider=BAOSTOCK, symbol=symbol, ok=False, category='UNAVAILABLE',
                  error_type=error, child_reaped=True)
    write_json(directory / 'failure.json', result)
    return result


class DataRouter(ThreeSourceRouter):
    def __init__(self, directory, required_sessions=None, minimum_rows=251):
        super().__init__(directory, required_sessions, minimum_rows)
        self.baostock_unavailable = None

    def fetch(self, symbol, start, end):
        selected, route = super().fetch(symbol, start, end)
        if selected is not None:
            return selected, route
        prior_finished = time.monotonic()
        directory = self.directory / symbol
        fallback = dict(symbol=symbol, start=start, end=end, provider=BAOSTOCK, selected_provider=None)
        if self.baostock_unavailable:
            fallback.update(ok=False, skipped=True, reason=self.baostock_unavailable)
        else:
            fallback['fallback_dispatch_gap_seconds'] = time.monotonic() - prior_finished
            result = collect(directory / BAOSTOCK, symbol, start, end)
            fallback['worker'] = result
            if result['ok']:
                try:
                    check = coverage(result, BAOSTOCK, symbol, start, end, route['required_sessions'], self.minimum_rows)
                except (OSError, ValueError, KeyError) as error:
                    fallback.update(ok=False, validation_error=str(error))
                else:
                    fallback.update(ok=check['accepted'], coverage=check)
                    if check['accepted']:
                        fallback['selected_provider'] = BAOSTOCK
                        selected = result
            else:
                fallback['ok'] = False
                if result['category'] == 'UNAVAILABLE':
                    self.baostock_unavailable = result['error_type']
        write_json(directory / 'raw_fallback.json', fallback)
        return selected, dict(route, ok=fallback['ok'], selected_provider=fallback['selected_provider'],
                              fourth_source=fallback)


class ASRDataClient(ThreeSourceClient):
    def __init__(self, directory, factor_profile=None, required_sessions=None, minimum_rows=251):
        super().__init__(directory, factor_profile, required_sessions, minimum_rows)
        self.router = DataRouter(self.directory / 'vendor', required_sessions, minimum_rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--symbol')
    parser.add_argument('--start')
    parser.add_argument('--end')
    parser.add_argument('--output')
    args = parser.parse_args()
    if args.worker is not None:
        worker(args.worker)
    else:
        if not all((args.symbol, args.start, args.end, args.output)):
            parser.error('--symbol, --start, --end and --output are required')
        record = ASRDataClient(args.output).fetch(args.symbol, args.start, args.end)
        print(json.dumps(record, ensure_ascii=False))
        raise SystemExit(0 if record['ok'] else 2)
