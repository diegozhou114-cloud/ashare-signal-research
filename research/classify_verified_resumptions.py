"""Reclassify frozen no-sale days using issuer-verified suspension bounds."""
from collections import Counter
from datetime import datetime, timezone
import gzip
import json
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from asr_inherited_pauses_v96 import classify, pause_on
from asr_net_cohorts_v94 import BoundedFrames, common_comparisons
from replay_verified_modern_cash import offline
from run_cash_conservation_v139 import ROOT, current_cases, key, read, sha, write


def verify_source(spec):
    source = read(spec['source_terms'])
    calendar = pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'],parse_dates=['date']).date)
    frames = BoundedFrames()
    facts = source['facts']
    for fact in facts:
        frame = frames[fact['symbol']]
        start,end = pd.Timestamp(fact['start_date']),pd.Timestamp(fact['end_date'])
        assert start in calendar and end in calendar and start < end
        actual = frame[(frame.index >= start) & (frame.index < end)]
        assert actual.empty or actual.raw_open.isna().all()
        assert end in frame.index and frame.loc[end, 'raw_open'] > 0
        for ref in fact['references']:
            assert sha(ref['source_file']) == ref['source_sha256']
            raw = PdfReader(ROOT/ref['source_file']).pages[ref['page']-1].extract_text()
            assert raw[ref['start']:ref['end']] == ref['quote']
    return facts, calendar


def run(protocol):
    spec = read(protocol)
    assert (ROOT/protocol).read_bytes() == subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)
    for name,digest in spec['frozen_sha256'].items():
        assert sha(name) == digest, name
    facts,calendar = verify_source(spec)
    merged, primary = [], []
    explained = 0
    newly = 0
    for detail, parent, digest, parent_digest, kind in current_cases(spec):
        old = parent['result']
        candidate = [row for row in old.get('unknown_execution_inputs', [])
                     if any(row['symbol']==fact['symbol'] for fact in facts)]
        result, proofs = (classify(dict(detail,result=old),facts,calendar) if candidate else (old,[]))
        for proof in proofs:
            order, = [row for row in detail['orders'] if (row['symbol'],row['date'],row['side']) ==
                      (proof['symbol'],proof['date'],'sell')]
            assert order['filled_qty'] == 0 and order['status']=='BLOCKED'
            assert all(order.get(field) is None for field in ('price','notional','fees','cash_after'))
            matched = pause_on(facts,proof['symbol'],proof['checked_suspended_date'])
            assert matched and matched['fact_id']==proof['fact_id']
        if not proofs:
            assert result == old
        if old['net_return'] is not None:
            assert result == old
        if proofs and old['slippage_bps']==spec['primary_cost_bps']:
            primary.append(dict(signal_date=old['signal_date'],model=old['model'],explained=len(proofs),
                                net_pnl_cny=result['net_pnl_cny'],remaining_reasons=result['reasons']))
        newly += old['net_return'] is None and result['net_return'] is not None
        explained += len(proofs)
        merged.append(dict(result=result,economic_source_kind=kind,economic_case_line_sha256=digest,
                           parent_classification_line_sha256=parent_digest,
                           new_no_sale_explanations=proofs,execution_replayed=False))
    results = [row['result'] for row in merged]
    assert len(results) == 6030
    totals = Counter('immature' if r['state']=='IMMATURE_H5_AT_FROZEN_END' else
                     'resolved' if r['net_return'] is not None else 'unresolved_mature' for r in results)
    assert totals['resolved'] == read(spec['parent_audit'])['totals']['resolved'] + newly
    data,report=ROOT/spec['audit_data_directory'],ROOT/spec['audit_report_directory']
    data.mkdir(parents=True,exist_ok=False)
    report.mkdir(parents=True,exist_ok=False)
    with (data/'classifications.jsonl.gz').open('xb') as raw, gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
        for row in merged:
            stream.write((json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n').encode())
    target = report/'verification.json'
    write(target,dict(status='PASS_DEFERRED_EXIT_NO_SALE_CLASSIFICATION',protocol_sha256=sha(protocol),
        verified_at=datetime.now(timezone.utc).isoformat(),totals=dict(totals),newly_resolved_cases=newly,
        explained_inputs=explained,primary_changes=primary,comparisons=common_comparisons(results),
        new_fills=0,qualified_win_rate=None,actual_broker_reconciled=False))
    print(target,dict(totals),primary)


if __name__=='__main__':
    with (patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),
          patch.object(socket,'getaddrinfo',offline)):
        run(sys.argv[1])
