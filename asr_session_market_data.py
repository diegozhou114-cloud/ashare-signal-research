"""Collect one unadjusted source table covering every requested ASR session."""
import argparse
from pathlib import Path

import pandas as pd

from asr_batch_market_data import BATCH_SIZE, PROVIDER, fetch_group, reusable_rows
from asr_eastmoney_pairs_v78 import write_json
from asr_forward_v53 import main_board
from asr_market_data_v111 import coverage, iso_day
from asr_open_market_data import ASRDataClient


def collect(symbols, start, end, output, *, required_sessions, minimum_rows=1, previous=None,
            factor_profile=None):
    start, end = iso_day(start), iso_day(end)
    required = sorted({end, *(iso_day(day) for day in required_sessions)})
    if (not symbols or len(symbols) != len(set(symbols)) or not all(map(main_board, symbols))
            or not start <= required[0] <= required[-1] <= end or not 1 <= minimum_rows <= 639):
        raise ValueError('Invalid symbols, session window, or minimum rows')
    output = Path(output).resolve()
    cached = reusable_rows(previous, set(symbols), start, end, minimum_rows) if previous else {}
    reused = {symbol: row for symbol, row in cached.items()
              if set(required).issubset(pd.read_parquet(row['bars'], columns=['date']).date)}
    output.mkdir(parents=True, exist_ok=False)
    if reused:
        write_json(output / 'reused_sources.json', list(reused.values()))

    client = ASRDataClient(output, factor_profile, required_sessions=required, minimum_rows=minimum_rows)
    individual = client.router
    batch_rows = {}

    class SessionRouter:
        unavailable = individual.unavailable

        def fetch(self, symbol, start, end):
            row = batch_rows.get(symbol)
            if row is not None:
                try:
                    check = coverage(row, PROVIDER, symbol, start, end, required, minimum_rows)
                except (OSError, ValueError, KeyError) as error:
                    check = dict(accepted=False, validation_error=str(error))
                write_json(output / 'tickflow' / (symbol + '_coverage.json'), check)
                if check['accepted']:
                    return row, dict(ok=True, selected_provider=PROVIDER, coverage=check)
            return individual.fetch(symbol, start, end)

    client.router = SessionRouter()
    results = dict(reused)
    pending = [symbol for symbol in symbols if symbol not in reused]
    batch_available = True
    for offset in range(0, len(pending), BATCH_SIZE):
        group = pending[offset:offset + BATCH_SIZE]
        if batch_available:
            batch = fetch_group(output / 'tickflow' / str(offset // BATCH_SIZE), group, start, end)
            batch_available = batch['available']
            batch_rows = batch['selected'] if batch_available else {}
        for symbol in group:
            results[symbol] = client.fetch(symbol, start, end)

    records = [results[symbol] for symbol in symbols]
    completed = sum(record['ok'] for record in records)
    write_json(output / 'manifest.json', dict(start=start, end=end, required_sessions=required,
               requested=len(symbols), completed=completed, source_complete=completed == len(symbols),
               reused=len(reused), records=records, qualified_win_rate=None))
    return records


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--symbols', type=Path, required=True, help='One main-board symbol per line')
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--require-session', action='append', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous', type=Path)
    parser.add_argument('--factor-profile', help='Registered same-session Sina factor snapshot')
    args = parser.parse_args()
    records = collect(args.symbols.read_text().split(), args.start, args.end, args.output,
                      required_sessions=args.require_session, previous=args.previous, factor_profile=args.factor_profile)
    print(f'{sum(record["ok"] for record in records)} / {len(records)} stocks')
    raise SystemExit(0 if all(record['ok'] for record in records) else 2)
