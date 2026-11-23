"""Bind exchange halt start dates to an independent exact no-trade row."""
from decimal import Decimal
import sys
from unittest.mock import patch

import pandas as pd

from asr_net_cohorts_v94 import BoundedFrames
import classify_archived_halts as engine
from run_cash_conservation_v139 import read, sha


def audit_sources(spec, calendar):
    source = read(spec['status_source_protocol'])
    captured = read(spec['status_collection'])
    assert captured['protocol_sha256'] == sha(spec['status_source_protocol'])
    checks = {(r['symbol'], r['date']): r for r in captured['records']}
    assert len(checks) == len(source['targets'])
    frames = BoundedFrames()
    facts, receipts = [], {}
    for request in source['targets']:
        symbol, day = request['symbol'], request['date']
        day_index = pd.Timestamp(day)
        assert day_index in calendar
        exchange = request['exchange_row']
        file = request['exchange_file']
        assert sha(file) == request['exchange_sha256'] and exchange in read(file)['result']
        assert exchange['controlType'] == 'TR' and exchange['type'] == 'LXTP'
        assert exchange['productCode'] == symbol[2:] and exchange['startStopDate'] == day.replace('-', '')
        check = checks[symbol, day]
        if check['outcome'] != 'OBSERVED_EXACT_DAY':
            continue
        assert sha(check['file']) == check['sha256']
        vendor = read(check['file'])
        assert vendor['symbol'] == symbol and vendor['query_start'] == vendor['query_end'] == day
        assert vendor['adjustflag'] == '3' and vendor['error_code'] == '0' and len(vendor['rows']) == 1
        record = dict(zip(vendor['fields'], vendor['rows'][0], strict=True))
        assert record == check['vendor_state'] and record['date'] == day and record['code'] == 'sh.' + symbol[2:]
        if (record['tradestatus'] != '0' or Decimal(record['volume']) != 0
                or Decimal(record['amount']) != 0 or day_index in frames[symbol].index):
            continue
        identity = f'SSE-BAOSTOCK-{symbol}-{day}'
        facts.append(dict(fact_id=identity, symbol=symbol, start_date=day, start_precision='OPEN',
                          end_date=day, end_kind='CONFIRMED_THROUGH_INCLUSIVE'))
        receipts[identity] = dict(exchange_file=file, exchange_sha256=request['exchange_sha256'],
                                  exchange=exchange, vendor_file=check['file'], vendor_sha256=check['sha256'],
                                  vendor_trade_status=record['tradestatus'], vendor_reported_volume=record['volume'],
                                  vendor_reported_turnover=record['amount'])
    return facts, receipts


if __name__ == '__main__':
    with patch.object(engine, 'audit_sources', audit_sources):
        engine.run(sys.argv[1])
