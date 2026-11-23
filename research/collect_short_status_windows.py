"""Reuse the issuer catalogue collector with shorter exact-date windows."""
from collections import defaultdict
from datetime import date, timedelta
import sys
from unittest.mock import patch

import asr_gap_catalog_v61 as collector


def short_windows(rows):
    per_symbol = defaultdict(set)
    for row in rows:
        per_symbol[row['symbol']].add(date.fromisoformat(row['exact_date']))
    windows = []
    for symbol, days in sorted(per_symbol.items()):
        current = None
        for day in sorted(days):
            start, end = day - timedelta(days=8), day + timedelta(days=5)
            if current and start <= date.fromisoformat(current['query_end']) + timedelta(days=1):
                current['query_end'] = end.isoformat()
                current['exact_dates'].append(day.isoformat())
            else:
                current = dict(symbol=symbol, query_start=start.isoformat(), query_end=end.isoformat(),
                               exact_dates=[day.isoformat()])
                windows.append(current)
    return sorted(windows, key=lambda row: (row['exact_dates'][0], row['symbol']))


if __name__ == '__main__':
    with (patch.object(collector, 'SPEC', sys.argv[1]),
          patch.object(collector, 'merged_queries', short_windows)):
        collector.collect()
