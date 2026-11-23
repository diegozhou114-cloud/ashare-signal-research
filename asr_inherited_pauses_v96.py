"""Bind inherited issuer evidence and reclassify sealed no-sale inputs only."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import gzip
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from unittest.mock import patch

import pandas as pd
import pymupdf

from asr_eastmoney_pairs_v78 import ROOT, sha, write_json
from asr_net_cohorts_v94 import common_comparisons


def read(path):
    return json.loads(Path(path).read_text())


def compact(text):
    return ''.join(text.split())


def has_date(text,day):
    target=tuple(map(int,day.split('-')))
    return target in [tuple(map(int,x)) for x in re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日',text)]


def validate_facts(facts):
    documents={};pages=set();spans=0
    for fact in facts:
        start,end=fact['start_date'],fact['end_date']
        if not start<=end or fact['end_kind'] not in ['RESUMPTION_EXCLUSIVE','CONFIRMED_THROUGH_INCLUSIVE']:
            raise ValueError('Unbounded or reversed state')
        for proof in fact['start_proofs']+fact['end_proofs']:
            path=ROOT/proof['source_file']
            if sha(path)!=proof['source_sha256'] or sha(ROOT/proof['visual_file'])!=proof['visual_sha256']:
                raise ValueError('Changed source or visual')
            if proof['source_file'] not in documents:documents[proof['source_file']]=pymupdf.open(path)
            pdf=documents[proof['source_file']];text=compact(pdf[proof['page']-1].get_text())
            if (hashlib.sha256(text.encode()).hexdigest()!=proof['compact_page_sha256'] or
                    text[proof['start']:proof['end']]!=proof['quote']):
                raise ValueError('Changed original quote')
            header=compact(pdf[0].get_text())[:350]
            if not re.search(r'(?:证券|股票)代码[：:；;]*'+fact['symbol'][2:],header):
                raise ValueError('Wrong stock identity')
            pages.add((proof['source_file'],proof['page']));spans+=1
        start_quotes=[p['quote'] for p in fact['start_proofs']]
        end_quotes=[p['quote'] for p in fact['end_proofs']]
        if not any(has_date(q,start) and '停牌' in q for q in start_quotes):
            raise ValueError('Start is not in affirmative source text')
        if fact['start_precision']=='OPEN' and not any('开市起停牌' in q for q in start_quotes):
            raise ValueError('Opening precision is not literal')
        if fact['start_precision'] not in ['OPEN','DATE_ONLY']:
            raise ValueError('Unknown opening precision')
        if fact['end_kind']=='RESUMPTION_EXCLUSIVE':
            if not any(has_date(q,end) and '复牌' in q and not re.search('预计|不晚于|最迟|争取|力争|拟于|如果|若',q) for q in end_quotes):
                raise ValueError('No affirmative resumption bound')
        elif not (any('停牌' in q and has_date(q,start) for q in end_quotes) and
                  any('截至' in q and has_date(q,end) for q in end_quotes) and
                  len({p['announcement_id'] for p in fact['end_proofs']})==1):
            raise ValueError('Continuation lacks linked affirmative state and as-of date')
    return dict(source_documents=len(documents),source_pages=len(pages),quote_spans=spans)


def pause_on(facts,symbol,day):
    for fact in facts:
        if fact['symbol']!=symbol or not fact['start_date']<=day<=fact['end_date']:
            continue
        if day==fact['start_date'] and fact['start_precision']!='OPEN':continue
        if day==fact['end_date'] and fact['end_kind']=='RESUMPTION_EXCLUSIVE':continue
        return fact
    return None


def classify(detail,facts,calendar):
    old=detail['result'];result=deepcopy(old)
    if old['state']=='IMMATURE_H5_AT_FROZEN_END':return result,[]
    remaining=[];explained=[]
    for unknown in old['unknown_execution_inputs']:
        symbol,day,reason=unknown['symbol'],unknown['date'],unknown['reason']
        order=next((r for r in detail['orders'] if (r['symbol'],r['date'],r['reason'],r['side'],r['filled_qty'])==
                    (symbol,day,reason,'sell',0)),None)
        check=day
        if reason=='MISSING_PREVIOUS_SESSION':check=str(calendar[calendar.get_loc(pd.Timestamp(day))-1].date())
        fact=pause_on(facts,symbol,check) if order and reason in ['MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION'] else None
        if fact:
            explained.append(dict(symbol=symbol,date=day,reason=reason,checked_suspended_date=check,
                fact_id=fact['fact_id'],claim='REVIEWED_NO_SALE_ONLY_NO_FILL_OR_QUOTE_CREATED'))
        else:remaining.append(unknown)
    result['unknown_execution_inputs']=remaining
    if not remaining:result['reasons']=[r for r in result['reasons'] if r!='EXECUTION_INPUT_UNRESOLVED']
    resolved=not result['reasons'] and all(r['state']=='KNOWN_DIAGNOSTIC' for r in detail['equity'])
    if resolved and old['net_return'] is None:
        assert not result['end_physical_shares'] and result['first_interruption'] is None
        assert all(c['active'] and c['paid'] and not c['remaining_qty'] and Decimal(c['locked_tax'])==Decimal(c['tax_paid']) for c in detail['claims'])
        pnl=Decimal(result['end_cash_cny'])-Decimal(200000)
        assert sum((Decimal(b['net_pnl_cny']) for b in detail['batches']),Decimal(0))==pnl
        result.update(state='RESOLVED_V96_REVIEWED_NO_SALE_CLASSIFICATION',net_pnl_cny=str(pnl),
                      net_return=float(pnl/200000),sleeve_positive=pnl>0)
    return result,explained


def run(protocol):
    spec=read(ROOT/protocol);commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip()
    assert subprocess.check_output(['git','show',commit+':'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    for p,h in spec['frozen_sha256'].items():assert sha(ROOT/p)==h,p
    assert {name:version(name) for name in spec['versions']}==spec['versions']
    out,public=ROOT/spec['data_directory'],ROOT/spec['report_directory']
    if out.exists() or public.exists():raise FileExistsError('No overwrite of prior attempts')
    out.mkdir(parents=True);public.mkdir(parents=True)
    facts=read(ROOT/spec['bindings'])['facts'];source_totals=validate_facts(facts)
    assert len(facts)==9 and source_totals==dict(source_documents=18,source_pages=19,quote_spans=20)
    write_json(out/'validated_facts.json',facts)
    calendar=pd.DatetimeIndex(pd.read_csv(ROOT/spec['calendar'],parse_dates=['date']).date)
    results=[];reclassified=0;newly_resolved=0;case_records=0;error=None
    try:
        with gzip.open(ROOT/spec['v95a_cases'],'rt') as prior,(out/'classifications.jsonl.gz').open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',mtime=0) as stream:
            for line in prior:
                detail=json.loads(line);result,explanations=classify(detail,facts,calendar)
                old=detail['result'];reclassified+=len(explanations);case_records+=1
                newly_resolved+=old['net_return'] is None and result['net_return'] is not None
                results.append(result)
                record=dict(result=result,new_no_sale_explanations=explanations,
                            source_case_line_sha256=hashlib.sha256(line.encode()).hexdigest(),
                            execution_replayed=False,original_economic_trace_unchanged=True)
                stream.write((json.dumps(record,ensure_ascii=False,allow_nan=False,separators=(',',':'))+'\n').encode())
        assert case_records==6030
    except Exception as exc:
        error=dict(type=type(exc).__name__,error=str(exc));raise
    finally:
        write_json(public/'case_results.json',results)
        write_json(public/'summary.json',dict(phase='v96-inherited-source-binding-and-no-sale-classification',
            finished_at=datetime.now(timezone.utc).isoformat(),registration_commit=commit,protocol_sha256=sha(ROOT/protocol),
            execution_error=error,case_records=case_records,source_totals=source_totals,
            reclassified_unknown_inputs=reclassified,newly_resolved_cases=newly_resolved,
            comparisons=common_comparisons(results) if case_records==6030 else None,
            new_http_requests=0,account_replays=0,new_fills=0,new_model_fits=0,unseen_return_samples=0,
            qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
            output_sha256={str(p.relative_to(ROOT)):sha(p) for base in [out,public] for p in sorted(base.rglob('*')) if p.is_file()}))


if __name__=='__main__':
    def prohibited(*args,**kwargs):raise AssertionError('Evidence binding is offline')
    with patch.object(socket.socket,'connect',prohibited),patch.object(socket.socket,'connect_ex',prohibited),patch.object(socket,'getaddrinfo',prohibited):
        run(sys.argv[1])
