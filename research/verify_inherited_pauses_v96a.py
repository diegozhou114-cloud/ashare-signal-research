"""Independent sealed-trace audit; does not import or execute the v96 classifier."""
from collections import Counter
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
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
MODELS=['asr','ridge','asr_ranker_v58']
COSTS=[5,10,20]


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def load(path):return json.loads(path.read_text())
def compact(text):return ''.join(text.split())
def dec(value):return Decimal(str(value))


def write(path,value):
    with path.open('x') as out:
        json.dump(value,out,ensure_ascii=False,indent=2,allow_nan=False);out.write('\n')


def contains_date(text,day):
    parts=tuple(map(int,day.split('-')))
    return parts in [tuple(map(int,t)) for t in re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日',text)]


def sources(facts):
    documents={};pages=set();spans=0;renders={}
    for fact in facts:
        starts=[];ends=[]
        assert fact['start_date']<=fact['end_date']
        assert fact['start_precision'] in ['OPEN','DATE_ONLY']
        assert fact['end_kind'] in ['RESUMPTION_EXCLUSIVE','CONFIRMED_THROUGH_INCLUSIVE']
        for group,texts in [(fact['start_proofs'],starts),(fact['end_proofs'],ends)]:
            for proof in group:
                name=proof['source_file'];path=ROOT/name
                assert sha(path)==proof['source_sha256']
                assert sha(ROOT/proof['visual_file'])==proof['visual_sha256']
                if name not in documents:documents[name]=PdfReader(path)
                pdf=documents[name];text=compact(pdf.pages[proof['page']-1].extract_text())
                header=compact(pdf.pages[0].extract_text())[:350]
                assert re.search(r'(?:证券|股票)代码[：:；;]*'+fact['symbol'][2:],header)
                assert proof['quote'] in text
                assert compact(proof['original_quoted_text'])==proof['quote']
                assert proof['comparison_mode']=='WHITESPACE_COMPACT_ONLY'
                # The independent parser confirms the literal quote. PyMuPDF only
                # verifies the previously registered character offsets and image binding.
                key=(name,proof['page'])
                if key not in renders:
                    doc=pymupdf.open(path);page=doc[proof['page']-1]
                    current=compact(page.get_text())
                    scale=1.2 if '/asr_v22/' in name else 1.4
                    fresh=page.get_pixmap(matrix=pymupdf.Matrix(scale,scale))
                    image=pymupdf.Pixmap(ROOT/proof['visual_file'])
                    assert (fresh.width,fresh.height,fresh.n)==(image.width,image.height,image.n)
                    assert fresh.samples==image.samples
                    renders[key]=current;doc.close()
                current=renders[key]
                assert hashlib.sha256(current.encode()).hexdigest()==proof['compact_page_sha256']
                assert current[proof['start']:proof['end']]==proof['quote']
                pages.add(key);spans+=1;texts.append(proof['quote'])
        assert any(contains_date(t,fact['start_date']) and '停牌' in t for t in starts)
        if fact['start_precision']=='OPEN':assert any('开市起停牌' in t for t in starts)
        if fact['end_kind']=='RESUMPTION_EXCLUSIVE':
            assert any(contains_date(t,fact['end_date']) and '复牌' in t and
                       not re.search('预计|不晚于|最迟|争取|力争|拟于|如果|若',t) for t in ends)
        else:
            assert len({p['announcement_id'] for p in fact['end_proofs']})==1
            assert any(contains_date(t,fact['start_date']) and '停牌' in t for t in ends)
            assert any(contains_date(t,fact['end_date']) and '截至' in t for t in ends)
    return dict(source_documents=len(documents),source_pages=len(pages),quote_spans=spans)


def explanation(unknown,orders,facts,previous):
    symbol,day,reason=unknown['symbol'],unknown['date'],unknown['reason']
    if reason not in {'MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION'}:return None
    if not any(o['symbol']==symbol and o['date']==day and o['reason']==reason and
               o['side']=='sell' and o['filled_qty']==0 for o in orders):return None
    checked=previous[day] if reason=='MISSING_PREVIOUS_SESSION' else day
    matches=[]
    for f in facts:
        lower=checked>=f['start_date'] if f['start_precision']=='OPEN' else checked>f['start_date']
        upper=checked<f['end_date'] if f['end_kind']=='RESUMPTION_EXCLUSIVE' else checked<=f['end_date']
        if f['symbol']==symbol and lower and upper:matches.append(f)
    assert len(matches)<=1
    if not matches:return None
    return dict(symbol=symbol,date=day,reason=reason,checked_suspended_date=checked,
                fact_id=matches[0]['fact_id'],claim='REVIEWED_NO_SALE_ONLY_NO_FILL_OR_QUOTE_CREATED')


def check_case(detail,new,facts,previous):
    old=detail['result'];result=new['result']
    assert new['execution_replayed'] is False and new['original_economic_trace_unchanged'] is True
    if old['state']=='IMMATURE_H5_AT_FROZEN_END':
        assert result==old and new['new_no_sale_explanations']==[]
        return False
    remaining=[];explained=[]
    for unknown in old['unknown_execution_inputs']:
        proof=explanation(unknown,detail['orders'],facts,previous)
        if proof:explained.append(proof)
        else:remaining.append(unknown)
    assert new['new_no_sale_explanations']==explained
    assert result['unknown_execution_inputs']==remaining
    reasons=[r for r in old['reasons'] if r!='EXECUTION_INPUT_UNRESOLVED' or remaining]
    assert result['reasons']==reasons
    variable={'unknown_execution_inputs','reasons','state','net_return','net_pnl_cny','sleeve_positive'}
    assert set(result)==set(old)
    assert all(result[k]==v for k,v in old.items() if k not in variable)
    resolved=not reasons and all(e['state']=='KNOWN_DIAGNOSTIC' for e in detail['equity'])
    if old['net_return'] is not None:
        assert resolved
        for k in ['state','net_return','net_pnl_cny','sleeve_positive']:assert result[k]==old[k]
        return False
    if not resolved:
        assert result['state']==old['state']
        assert result['net_return'] is result['net_pnl_cny'] is result['sleeve_positive'] is None
        return False
    assert old['first_interruption'] is None and old['end_physical_shares']==0
    assert not any(l['quantity'] for l in detail['physical_lots'])
    assert all(c['active'] and c['paid'] and not c['remaining_qty'] and
               dec(c['locked_tax'])==dec(c['tax_paid']) for c in detail['claims'])
    cash=Decimal(200000)+sum((dec(j['cash_delta']) for j in detail['simulated_journal']),Decimal(0))
    assert cash==dec(old['end_cash_cny'])==dec(detail['equity'][-1]['cash'])
    pnl=cash-Decimal(200000)
    assert sum((dec(b['net_pnl_cny']) for b in detail['batches']),Decimal(0))==pnl
    assert result['state']=='RESOLVED_V96_REVIEWED_NO_SALE_CLASSIFICATION'
    assert dec(result['net_pnl_cny'])==pnl and result['net_return']==float(pnl/200000)
    assert result['sleeve_positive']==(pnl>0)
    return True


def controls(facts,previous):
    rejected=[]
    for name,change in [('identity',lambda f:f.update(symbol='sh999999')),
                        ('unsupported_open',lambda f:f.update(start_precision='OPEN')),
                        ('unsupported_end',lambda f:f.update(end_date='2013-01-24'))]:
        altered=deepcopy(facts[:1]);change(altered[0])
        try:sources(altered)
        except AssertionError:rejected.append(name)
        else:raise AssertionError('Missed source corruption: '+name)
    f=facts[1];day=f['start_date']
    unknown=dict(symbol=f['symbol'],date=day,reason='MISSING_CURRENT_BAR')
    order=dict(**unknown,side='sell',filled_qty=0)
    assert explanation(unknown,[order],facts,previous)
    assert explanation(unknown,[{**order,'side':'buy'}],facts,previous) is None
    assert explanation(unknown,[{**order,'filled_qty':100}],facts,previous) is None
    assert explanation({**unknown,'date':f['end_date']},[{**order,'date':f['end_date']}],facts,previous) is None
    assert explanation({**unknown,'reason':'MISSING_PREVIOUS_SESSION'},
                       [{**order,'reason':'MISSING_PREVIOUS_SESSION'}],facts,previous) is None
    return rejected+['buy_not_exempt','nonzero_fill_not_exempt','resumption_not_exempt','previous_session_boundary']


def verify(protocol,audit_protocol):
    spec=load(ROOT/protocol);contract=load(ROOT/audit_protocol)
    for p,h in {**spec['frozen_sha256'],**contract['frozen_sha256']}.items():assert sha(ROOT/p)==h,p
    assert {n:version(n) for n in spec['versions']}==spec['versions']
    for p in [audit_protocol,contract['auditor']]:
        assert subprocess.check_output(['git','show','HEAD:'+p],cwd=ROOT)==(ROOT/p).read_bytes()
    public=ROOT/spec['report_directory'];data=ROOT/spec['data_directory']
    assert not (public/'verification.json').exists()
    summary=load(public/'summary.json');results=load(public/'case_results.json')
    assert summary['execution_error'] is None and summary['case_records']==len(results)==6030
    assert summary['protocol_sha256']==sha(ROOT/protocol)
    assert subprocess.check_output(['git','show',summary['registration_commit']+':'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    for p,h in summary['output_sha256'].items():assert sha(ROOT/p)==h,p
    bindings=load(ROOT/spec['bindings']);facts=bindings['facts']
    assert load(data/'validated_facts.json')==facts and len(facts)==9
    source_totals=sources(facts)
    assert source_totals==summary['source_totals']==dict(source_documents=18,source_pages=19,quote_spans=20)
    calendar=pd.read_csv(ROOT/spec['calendar']).date.tolist()
    previous=dict(zip(calendar[1:],calendar[:-1]))
    negative_controls=controls(facts,previous)
    totals=Counter();gaps=[];proof_rows=[];seen=[];changed=[]
    with gzip.open(ROOT/spec['v95a_cases'],'rt') as original,gzip.open(data/'classifications.jsonl.gz','rt') as classified:
        for line in original:
            detail=json.loads(line);record=json.loads(next(classified));old=detail['result'];r=record['result']
            assert record['source_case_line_sha256']==hashlib.sha256(line.encode()).hexdigest()
            newly=check_case(detail,record,facts,previous)
            seen.append(r);totals['cases']+=1
            immature=old['state']=='IMMATURE_H5_AT_FROZEN_END'
            totals['immature' if immature else 'mature']+=1
            totals['newly_resolved']+=newly
            totals['resolved']+=r['net_return'] is not None
            totals['original_resolved_preserved']+=old['net_return'] is not None
            totals['unresolved_mature']+=not immature and r['net_return'] is None
            totals['reclassified_unknown_inputs']+=len(record['new_no_sale_explanations'])
            identity={k:r[k] for k in ['signal_date','model','slippage_bps']}
            proof_rows.extend([{**identity,**p} for p in record['new_no_sale_explanations']])
            if newly:changed.append(identity)
            for u in r.get('unknown_execution_inputs',[]):gaps.append(dict(**identity,stage='SOURCE_INPUT',**u))
            if r.get('first_interruption'):
                u=r['first_interruption'];gaps.append(dict(**identity,stage='ACCOUNT_INTERRUPTION',date=u['date'],symbol=u.get('symbol',''),reason=u['reason']))
            if not immature:
                for lot in detail['physical_lots']:
                    if lot['quantity']:gaps.append(dict(**identity,stage='UNSOLD_POSITION',date=r['end_date'],symbol=lot['symbol'],reason='POSITION_RETAINED',quantity=lot['quantity']))
                if any(not c['active'] or not c['paid'] or c['remaining_qty'] or dec(c['locked_tax'])!=dec(c['tax_paid']) for c in detail['claims']):
                    gaps.append(dict(**identity,stage='UNSETTLED_RIGHT_OR_TAX',date=r['end_date'],symbol='',reason='KNOWN_CLAIM_OPEN'))
            if totals['cases']%900==0:print(dict(cases=totals['cases']),flush=True)
        assert next(classified,None) is None
    assert seen==results and totals['cases']==6030 and totals['mature']==6021 and totals['immature']==9
    assert summary['reclassified_unknown_inputs']==totals['reclassified_unknown_inputs']
    assert summary['newly_resolved_cases']==totals['newly_resolved']
    frame=pd.DataFrame(results);years=[]
    assert [r['slippage_bps'] for r in summary['comparisons']]==COSTS
    for comparison in summary['comparisons']:
        panel=frame[frame.slippage_bps.eq(comparison['slippage_bps'])].pivot(index='signal_date',columns='model',values='net_return').reindex(columns=MODELS)
        common=panel.dropna();assert comparison['scheduled_cohorts']==len(panel)==670
        assert comparison['common_resolved_cohorts']==len(common)
        assert comparison['unresolved_or_immature_cohorts']==670-len(common)
        assert comparison['complete_case_means_are_conditional_not_full_period'] is True
        for model in MODELS:
            assert abs(comparison['conditional_mean_net_returns'][model]-common[model].mean())<1e-15
            assert comparison['conditional_positive_sleeve_frequencies'][model]==common[model].gt(0).mean()
        for key,value in comparison['conditional_mean_paired_differences'].items():
            a,b=key.split('__minus__');assert abs(value-(common[a]-common[b]).mean())<1e-15
        for key in ['full_period_mean_net_returns','continuous_account_return','statistical_significance','qualified_win_rate']:assert comparison[key] is None
        for year,group in panel.groupby(panel.index.str[:4]):
            years.append(dict(year=year,slippage_bps=comparison['slippage_bps'],scheduled=len(group),common_resolved=len(group.dropna())))
    for key in ['new_http_requests','account_replays','new_fills','new_model_fits','unseen_return_samples']:assert summary[key]==0
    assert summary['model_promoted'] is False and summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    for name,rows in [('ordered_gap_queue.csv',gaps),('new_no_sale_explanations.csv',proof_rows),('coverage_by_year.csv',years)]:
        path=public/name
        if path.exists():raise FileExistsError(path)
        df=pd.DataFrame(rows)
        if 'date' in df:df=df.sort_values(['date','signal_date','symbol','model','slippage_bps'])
        df.to_csv(path,index=False)
    audit=dict(status='PASS_ORIGINAL_SOURCES_AND_ALL_SEALED_ECONOMIC_TRACES',verified_at=datetime.now(timezone.utc).isoformat(),
        auditor_sha256=sha(Path(__file__)),audit_protocol_sha256=sha(ROOT/audit_protocol),protocol_sha256=sha(ROOT/protocol),
        summary_sha256=sha(public/'summary.json'),source_totals=source_totals,totals=dict(totals),negative_controls=negative_controls,
        independent_text_parser='pypdf',original_offset_and_pixel_binding='PyMuPDF',source_images_pixel_identical=19,
        frozen_input_count=len(spec['frozen_sha256']),imports_classifier_or_executor=False,account_replays=0,new_http_requests=0,
        source_case_line_sha256_checked=6030,qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,
        changed_case_identities=changed,output_sha256={p.name:sha(p) for p in [public/'ordered_gap_queue.csv',public/'new_no_sale_explanations.csv',public/'coverage_by_year.csv']})
    write(public/'verification.json',audit)
    print(json.dumps({k:v for k,v in audit.items() if k!='changed_case_identities'},ensure_ascii=False))


if __name__=='__main__':
    def offline(*args,**kwargs):raise AssertionError('Audit is offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline):
        verify(*sys.argv[1:])
