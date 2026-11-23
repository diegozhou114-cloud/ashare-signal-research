"""Rebind existing audited no-sale facts to the latest immutable economics."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import gzip
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd

from asr_inherited_pauses_v96 import classify, validate_facts
from asr_net_cohorts_v94 import common_comparisons

ROOT = Path(__file__).resolve().parent


def read(path): return json.loads((ROOT/path).read_text())
def sha(path): return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()
def key(row): return tuple(row[k] for k in ('signal_date','model','slippage_bps'))


def write(path,value):
    with path.open('x') as stream:
        json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')


def current_cases(spec):
    replacements = {}
    for source in spec['economic_sources'][1:]:
        with gzip.open(ROOT/source['path'],'rt') as stream:
            for line in stream:
                row=json.loads(line);replacements[key(row['result'])]=(row['replay_detail'],hashlib.sha256(line.encode()).hexdigest(),source['kind'])
    with gzip.open(ROOT/spec['economic_sources'][0]['path'],'rt') as original,gzip.open(ROOT/spec['parent_classifications'],'rt') as parents:
        for line,parent_line in zip(original,parents,strict=True):
            base,parent=json.loads(line),json.loads(parent_line)
            assert key(base['result'])==key(parent['result'])
            detail,digest,kind=replacements.get(key(parent['result']),(base,hashlib.sha256(line.encode()).hexdigest(),'v95a'))
            assert (parent['economic_source_kind'],parent['economic_case_line_sha256'])==(kind,digest)
            yield detail,parent,digest,hashlib.sha256(parent_line.encode()).hexdigest(),kind


def census(spec,facts,calendar):
    # Only dates, order states and source bounds determine scope. No returns
    # or computed profitability participate in this target selection.
    previous=dict(zip(calendar[1:].strftime('%Y-%m-%d'),calendar[:-1].strftime('%Y-%m-%d')))
    matches=[];scanned=0
    for detail,parent,digest,parent_sha,kind in current_cases(spec):
        result=parent['result'];scanned+=1
        for u in result.get('unknown_execution_inputs',[]):
            if u['reason'] not in ('MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION'): continue
            orders=[o for o in detail['orders'] if (o['symbol'],o['date'],o['side'],o['reason'])==(u['symbol'],u['date'],'sell',u['reason'])]
            if len(orders)!=1 or orders[0]['filled_qty']!=0 or orders[0]['status']!='BLOCKED': continue
            if any(orders[0].get(k) is not None for k in ('price','notional','fees','cash_after')): continue
            checked=previous[u['date']] if u['reason']=='MISSING_PREVIOUS_SESSION' else u['date']
            fs=[f for f in facts if f['symbol']==u['symbol']
                and (checked>=f['start_date'] if f['start_precision']=='OPEN' else checked>f['start_date'])
                and (checked<f['end_date'] if f['end_kind']=='RESUMPTION_EXCLUSIVE' else checked<=f['end_date'])]
            assert len(fs)<=1
            if fs: matches.append(dict(signal_date=result['signal_date'],model=result['model'],slippage_bps=result['slippage_bps'],
                **u,checked_suspended_date=checked,fact_id=fs[0]['fact_id']))
    return dict(scanned_cases=scanned,matching_unknown_inputs=matches,
        affected_cases=len({(r['signal_date'],r['model'],r['slippage_bps']) for r in matches}),
        affected_anchors=sorted({r['signal_date'] for r in matches}))


def run(protocol):
    spec=read(protocol)
    assert subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    for p,h in spec['frozen_sha256'].items(): assert sha(p)==h,p
    assert read(spec['source_audit'])['status']=='PASS_ORIGINAL_SOURCES_AND_ALL_SEALED_ECONOMIC_TRACES'
    facts=read(spec['bindings'])['facts'];source_totals=validate_facts(facts)
    assert len(facts)==9 and source_totals==dict(source_documents=18,source_pages=19,quote_spans=20)
    calendar=pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'],parse_dates=['date']).date)
    scope=census(spec,facts,calendar);assert scope==read(spec['census']) and scope['scanned_cases']==6030
    data,public=ROOT/spec['data_directory'],ROOT/spec['report_directory']
    if data.exists() or public.exists(): raise FileExistsError('Write-once classification')
    data.mkdir(parents=True);public.mkdir(parents=True)
    records,results,proofs=[],[],[];counts=Counter();old_resolved=0;newly=[]
    for original,parent,digest,parent_sha,kind in current_cases(spec):
        detail=dict(original,result=deepcopy(parent['result']))
        result,explained=classify(detail,facts,calendar)
        if result['state']=='RESOLVED_V96_REVIEWED_NO_SALE_CLASSIFICATION' and parent['result']['net_return'] is None:
            result['state']='RESOLVED_V130_REBOUND_AUDITED_NO_SALE'
        if parent['result']['net_return'] is not None: assert result==parent['result'];old_resolved+=1
        elif result['net_return'] is not None: newly.append({k:result[k] for k in ('signal_date','model','slippage_bps')})
        counts['changed_results']+=result!=parent['result'];counts['explained_inputs']+=len(explained)
        records.append(dict(result=result,economic_source_kind=kind,economic_case_line_sha256=digest,
            parent_classification_line_sha256=parent_sha,execution_replayed=False,
            original_economic_trace_unchanged=True,new_no_sale_explanations=explained))
        results.append(result)
        proofs.extend(dict(signal_date=result['signal_date'],model=result['model'],slippage_bps=result['slippage_bps'],**p) for p in explained)
    expected=[{k:r[k] for k in ('signal_date','model','slippage_bps','symbol','date','reason','checked_suspended_date','fact_id')} for r in proofs]
    assert expected==scope['matching_unknown_inputs']
    assert len(results)==6030 and old_resolved==read(spec['parent_audit'])['totals']['resolved']
    with (data/'classifications.jsonl.gz').open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
        for r in records: stream.write((json.dumps(r,ensure_ascii=False,separators=(',',':'),allow_nan=False)+'\n').encode())
    write(public/'case_results.json',results)
    pd.DataFrame(proofs).to_csv(public/'new_no_sale_explanations.csv',index=False,mode='x')
    summary=dict(phase=spec['phase'],finished_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),
        source_totals=source_totals,total_cases=6030,changed_results=counts['changed_results'],
        explained_unknown_inputs=counts['explained_inputs'],prior_resolved_preserved=old_resolved,
        newly_resolved_cases=newly,resolved_cases=sum(r['net_return'] is not None for r in results),
        comparisons=common_comparisons(results),account_replays=0,new_fills=0,new_quotes=0,new_model_fits=0,new_http_requests=0,
        new_unseen_return_samples=0,actual_broker_reconciled=False,qualified_win_rate=None,whole_history_net_metrics=None,
        model_promoted=False,continuous_account=False,
        output_sha256={str(p.relative_to(ROOT)):sha(p) for folder in (data,public) for p in folder.rglob('*') if p.is_file()})
    write(public/'summary.json',summary)
    for p,h in spec['frozen_sha256'].items(): assert sha(p)==h,p
    print({k:v for k,v in summary.items() if k not in ('comparisons','output_sha256')})


if __name__=='__main__':
    def offline(*args,**kwargs): raise AssertionError('Classification is offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline): run(sys.argv[1])
