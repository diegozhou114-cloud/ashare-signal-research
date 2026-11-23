"""Apply verified opening pauses to frozen rejected buys."""
from collections import Counter
from datetime import datetime, timezone
import gzip
import json
import socket
import subprocess
import sys
from unittest.mock import patch

from asr_bulk_entry_v104a import batch_classify
from asr_inherited_pauses_v96 import pause_on
from asr_net_cohorts_v94 import common_comparisons
from classify_verified_resumptions import verify_source
from replay_verified_modern_cash import offline
from run_cash_conservation_v139 import ROOT, current_cases, read, sha, write


def run(protocol):
    spec=read(protocol)
    assert (ROOT/protocol).read_bytes()==subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)
    for name,digest in spec['frozen_sha256'].items():
        assert sha(name)==digest
    source, _ = verify_source(spec)
    merged, primary = [], []
    removed, newly = 0, 0
    for detail, parent, line, parent_line, kind in current_cases(spec):
        old=parent['result']
        candidates={}
        for row in old.get('unknown_execution_inputs',[]):
            if row['reason'] not in ('ENTRY_BAR_MISSING','MISSING_CURRENT_BAR'):
                continue
            symbol, day = row['symbol'], row['date']
            fact=pause_on(source,symbol,day)
            if fact:
                candidates[symbol,day]=dict(symbol=symbol,exact_opening_date=day,fact_id=fact['fact_id'])
        result, proofs = (batch_classify(dict(detail,result=old),list(candidates.values()))
                          if candidates else (old,[]))
        for proof in proofs:
            order, = [row for row in detail['orders'] if (row['symbol'],row['date'],row['side']) ==
                      (proof['symbol'],proof['date'],'buy')]
            assert order['filled_qty']==0 and order['status']=='BLOCKED'
            assert all(order.get(field) is None for field in ('batch_id','price','notional','fees','cash_after'))
            assert proof['fact_id']==candidates[proof['symbol'],proof['date']]['fact_id']
        if not proofs or old['net_return'] is not None:
            assert old==result
        if proofs and old['slippage_bps']==spec['primary_cost_bps']:
            primary.append(dict(signal_date=old['signal_date'],model=old['model'],explained=len(proofs),
                                net_pnl_cny=result['net_pnl_cny'],remaining_reasons=result['reasons']))
        removed+=len(proofs)
        newly+=old['net_return'] is None and result['net_return'] is not None
        merged.append(dict(result=result,economic_source_kind=kind,economic_case_line_sha256=line,
                           parent_classification_line_sha256=parent_line,
                           new_no_buy_explanations=proofs,execution_replayed=False))
    results=[row['result'] for row in merged]
    assert len(results)==6030
    totals=Counter('immature' if r['state']=='IMMATURE_H5_AT_FROZEN_END' else
                   'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in results)
    assert totals['resolved']==read(spec['parent_audit'])['totals']['resolved']+newly
    data,report=ROOT/spec['audit_data_directory'],ROOT/spec['audit_report_directory']
    data.mkdir(parents=True,exist_ok=False)
    report.mkdir(parents=True,exist_ok=False)
    with (data/'classifications.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
        for row in merged:
            stream.write((json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n').encode())
    out=report/'verification.json'
    write(out,dict(status='PASS_ISSUER_VERIFIED_OPENING_PAUSES_AND_REJECTED_BUYS',protocol_sha256=sha(protocol),
        verified_at=datetime.now(timezone.utc).isoformat(),totals=dict(totals),newly_resolved_cases=newly,
        reclassified_inputs=removed,primary_changes=primary,comparisons=common_comparisons(results),
        new_fills=0,qualified_win_rate=None,actual_broker_reconciled=False))
    print(out,dict(totals),primary)


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        run(sys.argv[1])
