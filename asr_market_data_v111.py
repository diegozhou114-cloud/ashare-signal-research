"""AKShare failover with explicit session coverage, preserving frozen ASR factors.

The existing SDK workers still own HTTP limits, hard deadlines and child reaping.
Only a complete table from one raw provider can reach canonical normalization.
"""
import argparse
from datetime import date
import json
from pathlib import Path
import time

import pandas as pd

from asr_akshare_router_live import DataRouter as FrozenRouter, run_provider
from asr_eastmoney_pairs_v78 import sha, write_json
from asr_forward_v53 import main_board
from asr_market_data import ASRDataClient as FrozenClient


def iso_day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError('Expected an explicit YYYY-MM-DD session')
    return value


def coverage(result, provider, symbol, start, end, required, minimum_rows):
    if result['provider'] != provider or result['symbol'] != symbol:
        raise ValueError('Worker identity/provider mismatch')
    if sha(result['bars']) != result['bars_sha256']:
        raise ValueError('Worker table fingerprint mismatch')
    bars = pd.read_parquet(result['bars'])
    days = bars['date'].map(iso_day)
    if days.duplicated().any() or not days.is_monotonic_increasing or not days.between(start, end).all():
        raise ValueError('Invalid source dates')
    missing = sorted(set(required) - set(days))
    return dict(accepted=len(bars) >= minimum_rows and not missing,
                rows=len(bars), minimum_rows=minimum_rows,
                missing_required_sessions=missing,
                absence_proves_suspension=False)


class DataRouter(FrozenRouter):
    def __init__(self, directory, required_sessions=None, minimum_rows=251):
        super().__init__(directory)
        if type(minimum_rows) is not int or minimum_rows < 1:
            raise ValueError('minimum_rows must be a positive integer')
        self.minimum_rows = minimum_rows
        self.required_sessions = None if required_sessions is None else tuple(iso_day(d) for d in required_sessions)
        if self.required_sessions == ():
            raise ValueError('At least one explicitly required session is necessary')

    def fetch(self, symbol, start, end):
        start, end = iso_day(start), iso_day(end)
        required = (end,) if self.required_sessions is None else self.required_sessions
        if not main_board(symbol) or start > end or any(not start <= d <= end for d in required):
            raise ValueError('Invalid main-board identity/range/required sessions')
        directory = self.directory / symbol
        directory.mkdir(parents=True, exist_ok=False)
        attempts, selected, previous_finished = [], None, None
        for provider in self.providers:
            if provider in self.unavailable:
                attempts.append(dict(provider=provider, skipped=True, reason=self.unavailable[provider]))
                continue
            dispatched = time.monotonic()
            result = run_provider(directory / provider, provider, symbol, start, end)
            attempt = dict(provider=provider, worker=result, accepted=False,
                           fallback_dispatch_gap_seconds=None if previous_finished is None else dispatched - previous_finished,
                           provider_elapsed_seconds=time.monotonic() - dispatched)
            previous_finished = time.monotonic()
            if result['ok']:
                try:
                    check = coverage(result, provider, symbol, start, end, required, self.minimum_rows)
                    attempt['coverage'] = check
                    attempt['accepted'] = check['accepted']
                    if check['accepted']:
                        selected = result
                        self.invalid_counts[provider] = 0
                    # Missing dates/short histories are stock-specific, never a batch outage.
                except (ValueError, KeyError, OSError) as error:
                    attempt['validation_error'] = str(error)
                    self.invalid_counts[provider] += 1
                    if self.invalid_counts[provider] >= 3:
                        self.unavailable[provider] = 'THREE_INVALID_PAIRS'
            elif result['category'] == 'UNAVAILABLE':
                self.unavailable[provider] = result.get('error_type', 'UNAVAILABLE')
            else:
                self.invalid_counts[provider] += 1
                if self.invalid_counts[provider] >= 3:
                    self.unavailable[provider] = 'THREE_INVALID_PAIRS'
            attempts.append(attempt)
            if selected is not None:
                break
        receipt = dict(symbol=symbol, start=start, end=end, required_sessions=list(required),
                       minimum_rows=self.minimum_rows, ok=selected is not None,
                       selected_provider=selected['provider'] if selected else None,
                       attempts=attempts, unavailable_for_remainder_of_run=dict(self.unavailable),
                       whole_pair_from_one_provider=True, absence_proves_suspension=False,
                       qualified_win_rate=None)
        write_json(directory / 'route.json', receipt)
        return selected, receipt


class ASRDataClient(FrozenClient):
    def __init__(self, directory, factor_profile=None, required_sessions=None, minimum_rows=251):
        super().__init__(directory, factor_profile)
        self.router = DataRouter(self.directory / 'vendor', required_sessions, minimum_rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbol', required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True, help='Last completed session, not an inferred calendar day')
    parser.add_argument('--output', required=True, help='A new write-once output directory')
    parser.add_argument('--required-session', action='append', help='Explicit required dates; defaults to end')
    parser.add_argument('--minimum-rows', type=int, default=251)
    parser.add_argument('--factor-profile')
    args = parser.parse_args()
    client = ASRDataClient(args.output, args.factor_profile, args.required_session, args.minimum_rows)
    result = client.fetch(args.symbol, args.start, args.end)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result['ok'] else 2)
