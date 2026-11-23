"""Replay one verified record-date overlay and reconcile its portfolio effects."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import json
import socket
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from asr_net_cohorts_v94 import BoundedFrames, common_comparisons
from run_cash_conservation_v139 import ROOT, current_cases, key, read, sha, write
from run_huatai_transfer_v186 import HuataiReplay, verified_event
import deferred_sleeve_v139 as sleeve
import run_shanghai_cash_batch_v183 as replay
import verify_cash_replay_v139 as cash_audit
from verify_shanghai_cash_batch_v183 import packet


def run(protocol):
    spec=read(protocol)
    source=read(spec['source_terms'])
    cash = read(spec['inherited_cash'])['accepted_events']
    events = replay.audited_events() + [verified_event(), *cash]
    base_classify = replay.classify

    def classify(*args):
        result, explanations = base_classify(*args)
        if result['net_return'] is not None:
            result['state'] = 'RESOLVED_V192_VERIFIED_RECORD_DATE'
        return result, explanations

    with (patch.object(replay,'new_events',return_value=[source['event']]),
          patch.object(replay,'audited_events',return_value=events),
          patch.object(replay,'classify',side_effect=classify),
          patch.object(sleeve,'PhysicalReplay',HuataiReplay)):
        replay.run(protocol)


def audit(protocol):
    spec=read(protocol)
    for name,digest in spec['frozen_sha256'].items():
        assert sha(name) == digest
    source=read(spec['source_terms'])
    event=source['event']
    assert sha(source['source_file']) == source['source_sha256']
    pdf=PdfReader(ROOT/source['source_file'])
    for ref in source['page_spans']:
        text=pdf.pages[ref['page']-1].extract_text()
        assert text[ref['start']:ref['end']] == ref['quote']
    base, changed = (pd.read_csv(ROOT/source[k]['file']) for k in ('catalog_before','catalog_after'))
    scope=base.symbol.eq(event['symbol']) & base.ex_date.eq(event['ex_date'])
    assert scope.sum()==1 and base.loc[scope,'record_date'].tolist()==[event['record_date']]
    assert not bool(base.loc[scope,'record_date_primary_verified'].item())
    base.loc[scope,'record_date_primary_verified']=True
    pd.testing.assert_frame_equal(base,changed)
    replays={key(r['result']):(r,digest) for r,digest in packet(spec['data_directory']+'/cases.jsonl.gz')}
    assert len(replays)==spec['expected_replays']
    report=ROOT/spec['report_directory']
    summary=read(report/'summary.json')
    assert summary['protocol_sha256']==sha(protocol)
    for name,digest in summary['output_sha256'].items():
        assert sha(name)==digest
    merged,affected=[],[]
    frames=BoundedFrames()
    standard_qty=cash_audit.qty_at

    def qty(detail,symbol,day):
        return standard_qty(detail,symbol,day) + sum(j['quantity'] for j in detail['simulated_journal']
            if j['kind']=='SIMULATED_PURE_TRANSFER_CREDIT' and j['symbol']==symbol and j['date']<=day)

    for detail,parent,digest,parent_sha,kind in current_cases(spec):
        prior=parent['result']
        identity=key(prior)
        result=prior
        if identity in replays:
            row,new_digest=replays[identity]
            assert (row['prior_economic_source_kind'],row['prior_economic_case_line_sha256'],
                    row['parent_classification_line_sha256']) == (kind,digest,parent_sha)
            result,trace=row['result'],row['replay_detail']
            unchanged=cash_audit.unchanged(trace,detail)
            assert unchanged == row['original_economic_trace_unchanged']
            if unchanged:
                assert result==prior
            else:
                assert prior['first_interruption']['symbol']==event['symbol']
                assert prior['first_interruption']['ex_date']==event['ex_date']
                assert trace['candidates']==detail['candidates']
                holding=qty(trace,event['symbol'],event['record_date'])
                assert holding==qty(detail,event['symbol'],event['record_date'])>=0
                cutoff=event['record_date'] if holding else event['ex_date']
                if holding:
                    stop=result['first_interruption']
                    assert (stop['symbol'],stop['date'],stop['clock'],stop['reason']) == (
                        event['symbol'],event['record_date'],'RECORD_CLOSE','UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE')
                    assert result['net_pnl_cny'] is None
                assert not any(c['event']['symbol']==event['symbol'] for c in trace['claims'])
                for name in ('orders','equity','simulated_journal'):
                    left,right=([r for r in t[name] if r['date']<cutoff] for t in (trace,detail))
                    assert cash_audit.stable_rows(left)==cash_audit.stable_rows(right)
                with patch.object(cash_audit,'qty_at',qty):
                    cash_audit.check_snapshots(trace,{r['symbol']:frames[r['symbol']] for r in trace['candidates']})
                if result['net_pnl_cny'] is not None:
                    pnl=Decimal(result['end_cash_cny'])-200000
                    assert pnl==Decimal(result['net_pnl_cny'])==sum(Decimal(r['net_pnl_cny']) for r in trace['batches'])
                    assert not result['reasons'] and result['end_physical_shares']==0
                affected.append(dict(signal_date=identity[0],model=identity[1],slippage_bps=identity[2],
                    net_pnl_cny=result['net_pnl_cny'],first_interruption=result['first_interruption'],
                    record_close_qty=holding))
            assert prior['net_return'] is None or prior==result
            digest,kind=new_digest,'v192'
        merged.append(dict(result=result,economic_source_kind=kind,economic_case_line_sha256=digest))
    census=read(spec['census'])
    assert {key(r) for r in affected}=={key(r) for r in census['target_interruptions']}
    results=[row['result'] for row in merged]
    assert len(results)==6030 and results==read(report/'case_results.json')
    totals=Counter('immature' if r['state']=='IMMATURE_H5_AT_FROZEN_END' else
        'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in results)
    comparisons=common_comparisons(results)
    assert comparisons==summary['comparisons']
    data,public=ROOT/spec['audit_data_directory'],ROOT/spec['audit_report_directory']
    data.mkdir(parents=True,exist_ok=False)
    public.mkdir(parents=True,exist_ok=False)
    with (data/'classifications.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
        for row in merged:
            stream.write((json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n').encode())
    result=public/'verification.json'
    write(result,dict(status='PASS_GONGDONG_RECORD_DATE_AND_6030_CASE_MERGE',verified_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol),totals=dict(totals),affected_cases=affected,comparisons=comparisons,
        qualified_win_rate=None,actual_broker_reconciled=False))
    print(result,dict(totals),affected)


if __name__=='__main__':
    def offline(*args,**kwargs):
        raise AssertionError('Historical review must be offline')

    with (patch.object(socket.socket,'connect',offline), patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        {'run':run,'audit':audit}[sys.argv[1]](sys.argv[2])
