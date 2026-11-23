"""Apply bounded official SSE history to frozen opening-order evidence."""
import argparse
import socket
from unittest.mock import patch

import pandas as pd

from asr_net_cohorts_v94 import BoundedFrames
from collect_sse_stock_suspensions import parameters, rows_from_response, URL
import classify_verified_entry_pauses as entry
import classify_verified_resumptions as exit_classification
from replay_verified_modern_cash import offline
from run_cash_conservation_v139 import ROOT, read, sha


def verify_source(spec):
    calendar=pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'],parse_dates=['date']).date)
    frames=BoundedFrames()
    facts={}
    for bundle in spec['exchange_packets']:
        plan=read(bundle['protocol'])
        receipt=read(bundle['collection'])
        assert receipt['protocol_sha256']==sha(bundle['protocol'])
        tasks={task['symbol']:task for task in plan['tasks']}
        for result in receipt['results']:
            if not result['ok']:
                continue
            task=tasks[result['symbol']]
            path=result['source_file']
            symbol=task['symbol']
            assert result['http_status']==200 and result['url']==URL and result['params']==parameters(task)
            assert sha(path)==result['source_sha256']
            rows=rows_from_response((ROOT/path).read_bytes(),task)
            assert rows==result['rows']
            for row in rows:
                if row['controlType']!='TR' or not row['endStopDate']:
                    continue
                begin,end=(pd.Timestamp(row[k]) for k in ('startStopDate','endStopDate'))
                full_day=row['type']=='LSTP' and row['stopTime']=='WH' and begin==end
                continuous=row['type']=='LXTP' and begin<end
                if not (full_day or continuous):
                    continue
                if begin not in calendar or end not in calendar or calendar[-1]<=end:
                    continue
                begin_text,end_text=str(begin.date()),str(end.date())
                covered=[d for d in task['exact_gap_dates'] if begin_text<=d<=end_text
                         and (full_day or begin_text<d)]
                if not covered:
                    continue
                following=calendar[calendar.get_loc(end)+1]
                frame=frames[symbol]
                after_open=frame[(frame.index>=begin if full_day else frame.index>begin) & (frame.index<=end)]
                if (not after_open.empty and after_open.raw_open.gt(0).any()
                        or following not in frame.index or not frame.loc[following,'raw_open']>0):
                    continue
                key=(symbol,begin_text,end_text)
                facts[key]=dict(fact_id='SSE-CLOSED-'+'-'.join(key),symbol=symbol,
                    start_date=begin_text,start_precision='OPEN' if full_day else 'DATE_ONLY',
                    end_date=str(following.date()),end_kind='RESUMPTION_EXCLUSIVE',
                    official_last_suspension_date=end_text,source_file=path)
    return list(facts.values()),calendar


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('leg',choices=('buy','sell'))
    parser.add_argument('protocol')
    args=parser.parse_args()
    module=entry if args.leg=='buy' else exit_classification
    with (patch.object(module,'verify_source',verify_source),
          patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        module.run(args.protocol)


if __name__=='__main__':
    main()
