"""Use exact vendor trade-status records to resolve archived zero-fill orders."""
from decimal import Decimal
import gzip
import json
import sys
from unittest.mock import patch

import pandas as pd

from asr_forward_baostock_v54 import FIELDS
import classify_archived_halts as engine
from run_cash_conservation_v139 import ROOT, read, sha


def audit_sources(spec, calendar):
    plan = spec['exact_status_plan']
    summary = read(spec['exact_status_collection'])
    assert summary['protocol_sha256'] == sha(plan)
    targets = [(row['symbol'], row['date']) for row in read(plan)['targets']]
    assert [(row['symbol'], row['date']) for row in summary['records']] == targets
    facts, provenance = [], {}
    for handle in summary['records']:
        symbol, day = handle['symbol'], handle['date']
        assert pd.Timestamp(day) in calendar and handle['outcome'] == 'OBSERVED_EXACT_DAY'
        receipt = handle['file']
        assert sha(receipt) == handle['sha256']
        source = read(receipt)
        assert source['symbol'] == symbol and source['query_start'] == source['query_end'] == day
        assert source['adjustflag'] == '3' and source['error_code'] == '0'
        assert source['fields'] == FIELDS.split(',') and len(source['rows']) == 1
        state = dict(zip(source['fields'], source['rows'][0], strict=True))
        assert state == handle['vendor_state'] and state['date'] == day and state['code'] == 'sz.' + symbol[2:]
        assert state['tradestatus'] == '0' and Decimal(state['volume']) == Decimal(state['amount']) == 0
        independent = spec['independent_raw'][symbol]
        with gzip.open(ROOT / independent, 'rt') as stream:
            archived = json.load(stream)
        assert archived['source'] == 'akshare_sina_encoded_raw' and archived['symbol'] == symbol
        assert archived['error_code'] == '0' and archived['start'] <= day <= archived['end']
        dates = {row[0] for row in archived['rows']}
        assert min(dates) < day < max(dates) and day not in dates
        fact_id = f'BAOSTOCK-SINA-{symbol}-{day}'
        facts.append(dict(fact_id=fact_id, symbol=symbol, start_date=day, end_date=day,
                          start_precision='OPEN', end_kind='CONFIRMED_THROUGH_INCLUSIVE'))
        provenance[fact_id] = dict(exact_status_file=receipt, exact_status_sha256=sha(receipt),
                                   archived_raw=independent, archived_raw_sha256=sha(independent),
                                   trade_status=state['tradestatus'], volume=state['volume'],
                                   amount=state['amount'])
    return facts, provenance


if __name__ == '__main__':
    with patch.object(engine, 'audit_sources', audit_sources):
        engine.run(sys.argv[1])
