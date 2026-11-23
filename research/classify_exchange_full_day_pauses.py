"""Apply exchange-reported whole-day pauses to exact historical rejected orders."""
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
    plan=read(spec['exchange_protocol'])
    receipt=read(spec['exchange_collection'])
    assert receipt['protocol_sha256']==sha(spec['exchange_protocol'])
    sources={row['symbol']:row for row in receipt['results']}
    requests={task['symbol']:task for task in plan['tasks']}
    sessions=pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'],parse_dates=['date']).date)
    frames=BoundedFrames()
    facts=[]
    for lead in spec['exact_pause_leads']:
        symbol,day=lead['symbol'],lead['day']
        record=sources[symbol]
        task=requests[symbol]
        assert record['ok'] and record['http_status']==200 and record['url']==URL
        assert record['params']==parameters(task)
        path=record['source_file']
        assert sha(path)==record['source_sha256']
        rows=rows_from_response((ROOT/path).read_bytes(),task)
        assert rows==record['rows']
        clock=day.replace('-','')
        assert sum(row['controlType']=='TR' and row['type']=='LSTP' and row['stopTime']=='WH'
            and row['startStopDate']==row['endStopDate']==clock for row in rows)==1
        moment=pd.Timestamp(day)
        following=sessions[sessions.get_loc(moment)+1]
        frame=frames[symbol]
        assert moment not in frame.index or pd.isna(frame.loc[moment,'raw_open'])
        assert following in frame.index and frame.loc[following,'raw_open']>0
        facts.append(dict(fact_id='SSE-WH-'+symbol+'-'+day,symbol=symbol,
            start_date=day,start_precision='OPEN',end_date=str(following.date()),end_kind='RESUMPTION_EXCLUSIVE'))
    return facts,sessions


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
