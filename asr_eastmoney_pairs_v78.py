"""Bounded Eastmoney/AKShare-compatible daily-pair validation; diagnostic only.

No historical PIT certification, refitting, orders, or performance estimation.
Raw HTTP bodies and every attempted request survive a source failure.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import time

import numpy as np
import pandas as pd
import requests

from asr_forward_v53 import current_session, feature_row, main_board, name_reason
from asr_forward_v53 import normalize_pair, score_same_input

ROOT = Path(__file__).resolve().parent
ENDPOINT = 'https://push2his.eastmoney.com/api/qt/stock/kline/get'
PREFIXES = ('sh600', 'sh601', 'sh603', 'sh605', 'sz000', 'sz001', 'sz002', 'sz003')
PILOTS = ('sh600000', 'sz000001', 'sh603486', 'sz002385')
COLUMNS = ('date', 'open', 'close', 'high', 'low', 'volume', 'amount')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    with Path(path).open('x') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def fixed_sample(universe):
    eligible = {row['symbol']: row for row in universe if row['reason'] is None}
    if len(eligible) != 3052 or not all(main_board(s) for s in eligible):
        raise ValueError('Expected the frozen 3052-identity main-board cohort')
    if not set(PILOTS) <= eligible.keys():
        raise ValueError('Missing original pilots')
    selected = list(PILOTS)
    for prefix in PREFIXES:
        candidates = [s for s in eligible if s.startswith(prefix) and s not in PILOTS]
        candidates.sort(key=lambda s: (hashlib.sha256(('asr-v78-source-only:' + s).encode()).hexdigest(), s))
        required = 8 - sum(s.startswith(prefix) for s in PILOTS)
        if len(candidates) < required:
            raise ValueError('Insufficient frozen identities for ' + prefix)
        selected.extend(candidates[:required])
    return [eligible[s] for s in selected]


def parameters(symbol, adjustment, start, end):
    if not main_board(symbol) or adjustment not in (0, 2):
        raise ValueError('Main-board identity and raw/hfq adjustment required')
    return dict(secid=('1.' if symbol.startswith('sh') else '0.') + symbol[2:],
                klt='101', fqt=str(adjustment), beg=start.replace('-', ''),
                end=end.replace('-', ''), lmt='1000',
                fields1='f1,f2,f3,f4,f5,f6',
                fields2='f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61')


def parse_payload(body, symbol, start, end):
    payload = json.loads(body)
    data = payload.get('data')
    if payload.get('rc') != 0 or not isinstance(data, dict):
        raise ValueError('Provider did not return successful kline data')
    expected_market = 1 if symbol.startswith('sh') else 0
    if data.get('code') != symbol[2:] or data.get('market') != expected_market:
        raise ValueError('Provider identity/market mismatch')
    if not isinstance(data.get('name'), str) or not data['name'].strip():
        raise ValueError('Missing provider identity name')
    lines = data.get('klines')
    if not isinstance(lines, list) or not lines:
        raise ValueError('Empty klines are not price coverage')
    rows = []
    for line in lines:
        parts = line.split(',')
        if len(parts) != 11:
            raise ValueError('Unexpected provider kline width')
        day = parts[0]
        if datetime.strptime(day, '%Y-%m-%d').strftime('%Y-%m-%d') != day:
            raise ValueError('Noncanonical provider date')
        if not start <= day <= end or datetime.strptime(day, '%Y-%m-%d').weekday() >= 5:
            raise ValueError('Date outside requested interval or on weekend')
        rows.append(parts[:7])
    return pd.DataFrame(rows, columns=COLUMNS), data['name']


def validate_pair(raw_body, hfq_body, symbol, start, end):
    raw, raw_name = parse_payload(raw_body, symbol, start, end)
    hfq, hfq_name = parse_payload(hfq_body, symbol, start, end)
    if raw_name != hfq_name:
        raise ValueError('Pair identity names differ')
    bars = normalize_pair(raw, hfq, end)
    hfq_amount = pd.to_numeric(hfq.amount, errors='raise').to_numpy()
    if not np.array_equal(bars.amount.to_numpy(), hfq_amount):
        raise ValueError('Raw/hfq amount disagree')
    # Independent dimensional guard: hands -> shares; never manufacture amount.
    shares = bars.volume * 100
    lower = bars.raw_low * (shares - 100).clip(lower=0) * .99
    upper = bars.raw_high * (shares + 100) * 1.01
    traded = bars.volume.gt(0)
    if ((traded & (~bars.amount.between(lower, upper) | bars.amount.le(0))) |
            (~traded & bars.amount.ne(0))).any():
        raise ValueError('Raw amount/volume unit or price-envelope mismatch')
    facts = dict(symbol=symbol, provider_name=raw_name, rows=len(bars),
                 first=bars.date.iloc[0], last=bars.date.iloc[-1],
                 has_end_date=bool(bars.date.iloc[-1] == end),
                 volume_unit='hands_100_shares', amount_unit='CNY_provider_reported',
                 raw_hfq_date_volume_amount_equal=True,
                 historical_st_complete=False, historical_pit_complete=False)
    return bars, facts


class AccessRestricted(RuntimeError):
    pass


class Collector:
    """One serialized session, bounded calls, no retry, redirect or host fallback."""
    def __init__(self, directory, maximum_requests, gap_seconds, session=None):
        self.directory = Path(directory)
        self.maximum_requests = maximum_requests
        self.gap_seconds = gap_seconds
        self.session = session if session is not None else requests.Session()
        self.count = 0
        self.last_finished = None

    def fetch(self, symbol, adjustment, start, end):
        if self.count >= self.maximum_requests:
            raise ValueError('Registered request budget exhausted')
        if self.last_finished is not None:
            time.sleep(max(0, self.gap_seconds - (time.monotonic() - self.last_finished)))
        self.count += 1
        directory = self.directory / f'{self.count:03d}_{symbol}_fqt{adjustment}'
        directory.mkdir(parents=True, exist_ok=False)
        params = parameters(symbol, adjustment, start, end)
        receipt = dict(started_at=utcnow(), sequence=self.count, url=ENDPOINT,
                       params=params, retries=0, redirects_followed=0)
        write_json(directory / 'request.json', receipt)
        try:
            response = self.session.get(ENDPOINT, params=params, timeout=(5, 15),
                                        allow_redirects=False)
            body = response.content
            (directory / 'response.bin').write_bytes(body)
            receipt.update(http_status=response.status_code, response_bytes=len(body),
                           response_sha256=hashlib.sha256(body).hexdigest())
            if response.status_code in (301, 302, 303, 307, 308, 401, 403, 407, 429, 451):
                raise AccessRestricted('Access restriction or redirect; stop without bypass')
            response.raise_for_status()
            if b'<html' in body[:1024].lower() or b'<!doctype html' in body[:1024].lower():
                raise AccessRestricted('HTML/verification response; stop without bypass')
            if len(body) > 512000:
                raise ValueError('Unexpected response size')
            receipt['ok'] = True
            return body
        except Exception as error:
            receipt.update(ok=False, error_type=type(error).__name__, error=str(error)[:1000])
            raise
        finally:
            self.last_finished = time.monotonic()
            receipt['finished_at'] = utcnow()
            write_json(directory / 'receipt.json', receipt)


def run(spec_file):
    spec_path = ROOT / spec_file
    spec = json.loads(spec_path.read_text())
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    if subprocess.check_output(['git', 'show', commit + ':' + spec_file], cwd=ROOT) != spec_path.read_bytes():
        raise ValueError('Protocol must be committed before collection')
    for file, expected in spec['frozen_sha256'].items():
        if sha(ROOT / file) != expected:
            raise ValueError('Changed registered input: ' + file)
    current_session(spec['end'], datetime.now(timezone.utc))
    universe = json.loads((ROOT / spec['universe']).read_text())
    if spec['samples'] != fixed_sample(universe):
        raise ValueError('Changed fixed sample')
    if (spec['maximum_requests'], spec['minimum_gap_seconds'], spec['consecutive_failure_stop']) != (128, .5, 3):
        raise ValueError('Changed bounded collection controls')
    if datetime.fromisoformat(spec['registered_at']) > datetime.now(timezone.utc):
        raise ValueError('Future registration')
    directory, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    directory.mkdir(parents=True, exist_ok=False)
    public.mkdir(parents=True, exist_ok=False)
    write_json(directory / 'registration.json', dict(commit=commit, spec_sha256=sha(spec_path), started_at=utcnow()))
    collector = Collector(directory / 'http', spec['maximum_requests'], spec['minimum_gap_seconds'])
    records, features, failures, halted = [], [], 0, None
    started_at, started, execution_error = utcnow(), time.monotonic(), None
    try:
        for index, row in enumerate(spec['samples']):
            if index == 4 and not all(r['ok'] and r['has_end_date'] and r['rows'] >= 251 for r in records):
                halted = 'PILOT_GATE_FAILED'
                break
            symbol = row['symbol']
            record = dict(symbol=symbol, frozen_name=row['name'], ok=False)
            try:
                raw = collector.fetch(symbol, 0, spec['start'], spec['end'])
                hfq = collector.fetch(symbol, 2, spec['start'], spec['end'])
                bars, facts = validate_pair(raw, hfq, symbol, spec['start'], spec['end'])
                path = directory / (symbol + '.parquet')
                bars.to_parquet(path, index=False, compression='zstd')
                record.update(facts, ok=True, bars=str(path.relative_to(ROOT)), bars_sha256=sha(path))
                values, reason = feature_row(bars, spec['end'])
                reason = name_reason(facts['provider_name']) or reason
                record['feature_exclusion_reason'] = reason
                if reason is None:
                    values['date'], values['symbol'] = spec['end'], symbol
                    values['turnover20'] = float(bars.amount.tail(20).mean())
                    features.append(values)
                failures = 0
            except Exception as error:
                record.update(ok=False, error_type=type(error).__name__, error=str(error)[:1000])
                failures += 1
                if isinstance(error, AccessRestricted):
                    halted = 'ACCESS_RESTRICTION_STOP'
                elif failures >= spec['consecutive_failure_stop']:
                    halted = 'THREE_CONSECUTIVE_FAILURES'
            records.append(record)
            write_json(directory / (symbol + '.json'), record)
            print(json.dumps(dict(completed=len(records), requests=collector.count, **record), ensure_ascii=False), flush=True)
            if halted:
                break
        complete = len(records) == 64 and all(r['ok'] for r in records)
        scores = {}
        if complete and features:
            current_session(spec['end'], datetime.now(timezone.utc))
            import joblib
            bundles = {name: joblib.load(ROOT / file) for name, file in spec['models'].items()}
            if any(list(b['features']) != list(bundles['asr']['features']) for b in bundles.values()):
                raise ValueError('All three models must share exactly the same feature order')
            panel = pd.concat(features, ignore_index=True).sort_values('symbol').reset_index(drop=True)
            panel.to_parquet(directory / 'features.parquet', index=False)
            for name, ranking in score_same_input(panel, bundles).items():
                path = public / (name + '__diagnostic_ranking.csv')
                ranking.to_csv(path, index=False)
                scores[name] = dict(rows=len(ranking), file=str(path.relative_to(ROOT)), sha256=sha(path))
    except Exception as error:
        execution_error = dict(error_type=type(error).__name__, error=str(error)[:1000])
        raise
    finally:
        collector.session.close()
        receipts = {str(p.relative_to(directory)): sha(p) for p in sorted((directory / 'http').rglob('*')) if p.is_file()}
        summary = dict(phase='v78-bounded-eastmoney-pair-validation',
                       scope='FIXED_64_SAMPLE_SOURCE_AND_SCORING_DIAGNOSTIC_ONLY',
                       registration_commit=commit, spec_sha256=sha(spec_path),
                       started_at=started_at, finished_at=utcnow(), elapsed_seconds=time.monotonic() - started,
                       requested_symbols=64, attempted_symbols=len(records),
                       valid_pairs=sum(r['ok'] for r in records), http_requests=collector.count,
                       current_end_date_pairs=sum(r['ok'] and r['has_end_date'] for r in records),
                       unattempted_symbols=[r['symbol'] for r in spec['samples'][len(records):]],
                       halted_reason=halted, execution_error=execution_error,
                       sample_complete=len(records) == 64 and all(r['ok'] for r in records),
                       diagnostic_feature_rows=sum(len(x) for x in features), records=records,
                       raw_receipts_sha256=receipts, diagnostic_scores=locals().get('scores', {}),
                       full_pool_validated=False, new_full_pool_signal_days=0,
                       provider_historical_st_available=False, historical_pit_complete=False,
                       source_calendar_completeness_certified=False,
                       new_training_runs=0, new_account_replays=0, parameter_search=False,
                       qualified_win_rate=None, whole_history_net_metrics=None)
        if (directory / 'features.parquet').exists():
            summary['features_sha256'] = sha(directory / 'features.parquet')
        write_json(public / 'summary.json', summary)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spec', required=True)
    args = parser.parse_args()
    result = run(args.spec)
    print(json.dumps({k: v for k, v in result.items() if k not in ('records', 'raw_receipts_sha256')}, ensure_ascii=False))
