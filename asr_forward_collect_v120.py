"""Use session-aware AKShare failover in the unchanged original-pool collector."""
from functools import partial

from asr_market_data_v111 import ASRDataClient
from asr_quote_eval_v81 import collect_originals as frozen_collect


def collect_originals(symbols, cache, directory, day, maximum_http_requests, factor_profile=None):
    # 251 rows remains a model feature requirement. A valid newly listed short
    # history is retained as source evidence and excluded by the frozen features.
    factory = partial(ASRDataClient, required_sessions=[day], minimum_rows=1)
    return frozen_collect(symbols, cache, directory, day, maximum_http_requests, factor_profile, client_factory=factory)
