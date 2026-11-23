"""Keep all identities, relaxing latest-bar coverage only for bound exclusions."""
from functools import partial

import pandas as pd

from asr_forward_akshare_v80 import checked
from asr_market_data_v111 import ASRDataClient
from asr_quote_eval_v81 import collect_originals as frozen_collect


def collect_originals(symbols, cache, directory, day, maximum_http_requests,
                      factor_profile=None, required_by_symbol=None):
    required = required_by_symbol or {}
    if cache or factor_profile or not set(required).issubset(symbols):
        raise ValueError('Suspension capture requires a live, complete original pool')
    if any(len(days) != 1 or days[0] >= day for days in required.values()):
        raise ValueError('Invalid bound pre-suspension source session')

    class Client(ASRDataClient):
        def fetch(self, symbol, start, end):
            self.router.required_sessions = tuple(required.get(symbol, [end]))
            row = super().fetch(symbol, start, end)
            if row['ok'] and symbol in required:
                bars = pd.read_parquet(checked(row['bars'], row['bars_sha256']))
                if bars.date.gt(required[symbol][0]).any():
                    row = dict(row, ok=False, reason='PRIMARY_SUSPENSION_CONFLICTS_WITH_SIGNAL_DAY_BAR')
            return row

    factory = partial(Client, required_sessions=[day], minimum_rows=1)
    return frozen_collect(symbols, {}, directory, day, maximum_http_requests, client_factory=factory)
