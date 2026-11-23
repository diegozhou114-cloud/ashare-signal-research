"""Admit an exchange's explicit full-day record regardless of later resumption."""
import sys
from unittest.mock import patch

import pandas as pd

from asr_net_cohorts_v94 import BoundedFrames
import classify_archived_halts as replay
from collect_sse_stock_suspensions import URL, parameters, rows_from_response
from run_cash_conservation_v139 import ROOT, read, sha


def audit_sources(spec, calendar):
    frames = BoundedFrames()
    facts = {}
    evidence = {}
    for packet in spec['exchange_packets']:
        protocol = read(packet['protocol'])
        collection = read(packet['collection'])
        assert collection['protocol_sha256'] == sha(packet['protocol'])
        requests = {task['symbol']: task for task in protocol['tasks']}
        for row in collection['results']:
            if not row['ok']:
                continue
            symbol = row['symbol']
            task = requests[symbol]
            assert row['http_status'] == 200 and row['url'] == URL and row['params'] == parameters(task)
            source = row['source_file']
            assert sha(source) == row['source_sha256']
            originals = rows_from_response((ROOT / source).read_bytes(), task)
            assert originals == row['rows']
            wanted = set(task['exact_gap_dates'])
            for office_row in originals:
                start = office_row['startStopDate']
                if not (office_row['controlType'] == 'TR' and office_row['type'] == 'LSTP'
                        and office_row['stopTime'] == 'WH' and office_row['endStopDate'] == start):
                    continue
                day = pd.to_datetime(start, format='%Y%m%d')
                iso = day.date().isoformat()
                if iso not in wanted or day not in calendar:
                    continue
                table = frames[symbol]
                if day in table.index and pd.notna(table.at[day, 'raw_open']) and table.at[day, 'raw_open'] > 0:
                    continue
                identity = f'SSE-{symbol}-{iso}-FULL-DAY'
                fact = dict(fact_id=identity, symbol=symbol, start_date=iso, start_precision='OPEN',
                            end_date=iso, end_kind='CONFIRMED_THROUGH_INCLUSIVE')
                bound = dict(source_file=source, source_sha256=sha(source), row=office_row)
                if identity in facts:
                    assert facts[identity] == fact and evidence[identity]['row'] == office_row
                facts[identity], evidence[identity] = fact, bound
    return list(facts.values()), evidence


if __name__ == '__main__':
    with patch.object(replay, 'audit_sources', audit_sources):
        replay.run(sys.argv[1])
