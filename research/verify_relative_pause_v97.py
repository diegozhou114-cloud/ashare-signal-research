"""Independent pypdf and sealed-cash audit; no classifier/executor imports."""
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


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def read(path):return json.loads(path.read_text())
def compact(text):return ''.join(text.split())
def dec(value):return Decimal(str(value))


def write(path,value):
    with path.open('x') as out:json.dump(value,out,ensure_ascii=False,indent=2,allow_nan=False);out.write('\n')


def source_check(binding):
    assert binding['symbol']=='sh600803' and binding['actual_start_date_certified'] is False
    catalog_path=ROOT/binding['catalog_file'];assert sha(catalog_path)==binding['catalog_sha256']
    catalog=read(catalog_path);quotes={};pages=set()
    for p in binding['proofs']:
        path=ROOT/p['source_file'];assert sha(path)==p['source_sha256']
        original=PdfReader(path);text=compact(original.pages[p['page']-1].extract_text())
        assert p['quote'] in text and re.search('证券代码[：:]*600803',text[:200])
        rows=[r for r in catalog['rows'] if r['announcement_id']==p['announcement_id']]
        assert len(rows)==1 and rows[0]['symbol']=='sh600803'
        assert rows[0]['published_date']==p['published_date'] and rows[0]['url']==p['url']
        assert sha(ROOT/p['visual_file'])==p['visual_sha256']
        doc=pymupdf.open(path);page=doc[p['page']-1];offset_text=compact(page.get_text())
        assert hashlib.sha256(offset_text.encode()).hexdigest()==p['compact_page_sha256']
        assert offset_text[p['start']:p['end']]==p['quote']
        fresh=page.get_pixmap(matrix=pymupdf.Matrix(1.4,1.4));old=pymupdf.Pixmap(ROOT/p['visual_file'])
        assert (fresh.width,fresh.height,fresh.n,fresh.samples)==(old.width,old.height,old.n,old.samples)
        if p['role']=='SIGNATURE_DAY':assert text.endswith(p['quote'])
        quotes[p['role']]=p;pages.add((p['source_file'],p['page']));doc.close()
    assert len(pages)==2 and len(binding['proofs'])==3
    assert quotes['RELATIVE_START']['announcement_id']==quotes['SIGNATURE_DAY']['announcement_id']=='62065715'
    assert quotes['RELATIVE_START']['source_file']==quotes['SIGNATURE_DAY']['source_file']
    assert quotes['RESUMPTION']['announcement_id']=='62093202'
    assert quotes['RELATIVE_START']['quote']=='根据相关规定，公司股票自即日起停牌，待公司公告中国证监会上市公司并购重组审核委员会审核结果后复牌。'
    assert quotes['SIGNATURE_DAY']['quote']=='2013年1月24日'
    assert quotes['RESUMPTION']['quote']=='本公司股票将于2013年2月1日起复牌。'
    assert binding['signature_day']=='2013-01-24' and binding['catalog_day']==quotes['RELATIVE_START']['published_date']=='2013-01-25'
    assert binding['strict_lower_bound_date']==max(binding['signature_day'],binding['catalog_day'])=='2013-01-25'
    assert binding['resumption_exclusive_date']=='2013-02-01'


def verify(protocol,audit_protocol):
    spec=read(ROOT/protocol);contract=read(ROOT/audit_protocol)
    for p,h in {**spec['frozen_sha256'],**contract['frozen_sha256']}.items():assert sha(ROOT/p)==h,p
    assert {n:version(n) for n in spec['versions']}==spec['versions']
    for p in [audit_protocol,contract['auditor']]:assert subprocess.check_output(['git','show','HEAD:'+p],cwd=ROOT)==(ROOT/p).read_bytes()
    public=ROOT/spec['report_directory'];data=ROOT/spec['data_directory']
    for name in ['verification.json','ordered_gap_queue.csv','new_no_sale_explanations.csv','coverage_by_year.csv']:assert not (public/name).exists()
    binding=read(ROOT/spec['binding']);source_check(binding)
    for key,value in [('strict_lower_bound_date','2013-01-24'),('resumption_exclusive_date','2013-02-04'),('actual_start_date_certified',True)]:
        changed=deepcopy(binding);changed[key]=value
        try:source_check(changed)
        except AssertionError:pass
        else:raise AssertionError('Missed bound mutation '+key)
    fact=read(data/'validated_facts.json');assert len(fact)==1
    assert fact[0]==dict(fact_id='v97_sh600803_relative_start_conservative',symbol='sh600803',start_date='2013-01-25',
        start_precision='DATE_ONLY',end_date='2013-02-01',end_kind='RESUMPTION_EXCLUSIVE',
        start_date_is_classification_bound_not_actual_effective_date=True,original_binding=binding)
    calendar=pd.read_csv(ROOT/spec['calendar']).date.tolist();previous=dict(zip(calendar[1:],calendar[:-1]))
    summary=read(public/'summary.json');published=read(public/'case_results.json')
    assert summary['protocol_sha256']==sha(ROOT/protocol)
    assert subprocess.check_output(['git','show',summary['registration_commit']+':'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    for p,h in summary['output_sha256'].items():assert sha(ROOT/p)==h,p
    totals=Counter();results=[];gaps=[];proof_rows=[];changed=[]
    variable={'unknown_execution_inputs','reasons','state','net_return','net_pnl_cny','sleeve_positive'}
    with (gzip.open(ROOT/spec['v95a_cases'],'rt') as traces,gzip.open(ROOT/spec['v96_classifications'],'rt') as parent,
          gzip.open(data/'classifications.jsonl.gz','rt') as current):
        for line in traces:
            detail=json.loads(line);parent_line=next(parent);prior=json.loads(parent_line);new=json.loads(next(current))
            digest=hashlib.sha256(line.encode()).hexdigest()
            assert prior['source_case_line_sha256']==new['source_case_line_sha256']==digest
            assert new['parent_classification_line_sha256']==hashlib.sha256(parent_line.encode()).hexdigest()
            assert new['execution_replayed'] is False and new['original_economic_trace_unchanged'] is True
            old=prior['result'];r=new['result'];identity={k:r[k] for k in ['signal_date','model','slippage_bps']}
            totals['cases']+=1;results.append(r)
            immature=old['state']=='IMMATURE_H5_AT_FROZEN_END'
            totals['immature' if immature else 'mature']+=1
            if immature:
                assert r==old and new['new_no_sale_explanations']==[];continue
            explained=[];remaining=[]
            for u in old['unknown_execution_inputs']:
                symbol,day,reason=u['symbol'],u['date'],u['reason']
                check=previous[day] if reason=='MISSING_PREVIOUS_SESSION' else day
                no_sale=any(o['symbol']==symbol and o['date']==day and o['reason']==reason and o['side']=='sell' and o['filled_qty']==0 for o in detail['orders'])
                eligible=(symbol=='sh600803' and '2013-01-25'<check<'2013-02-01' and no_sale and
                          reason in {'MISSING_CURRENT_BAR','MISSING_RAW_OPEN','MISSING_PREVIOUS_SESSION'})
                if eligible:explained.append(dict(symbol=symbol,date=day,reason=reason,checked_suspended_date=check,
                    fact_id='v97_sh600803_relative_start_conservative',claim='REVIEWED_NO_SALE_ONLY_NO_FILL_OR_QUOTE_CREATED'))
                else:remaining.append(u)
            assert new['new_no_sale_explanations']==explained and r['unknown_execution_inputs']==remaining
            reasons=[x for x in old['reasons'] if x!='EXECUTION_INPUT_UNRESOLVED' or remaining]
            assert r['reasons']==reasons and set(r)==set(old)
            assert all(r[k]==v for k,v in old.items() if k not in variable)
            resolved=not reasons and all(e['state']=='KNOWN_DIAGNOSTIC' for e in detail['equity'])
            totals['reclassified_unknown_inputs']+=len(explained)
            if old['net_return'] is not None:
                assert resolved
                for k in ['state','net_return','net_pnl_cny','sleeve_positive']:assert r[k]==old[k]
                totals['original_resolved_preserved']+=1
            elif resolved:
                assert old['end_physical_shares']==0 and old['first_interruption'] is None
                assert not any(l['quantity'] for l in detail['physical_lots'])
                assert all(c['active'] and c['paid'] and not c['remaining_qty'] and dec(c['locked_tax'])==dec(c['tax_paid']) for c in detail['claims'])
                cash=Decimal(200000)+sum((dec(j['cash_delta']) for j in detail['simulated_journal']),Decimal(0))
                assert cash==dec(old['end_cash_cny'])==dec(detail['equity'][-1]['cash'])
                pnl=cash-Decimal(200000);assert sum((dec(b['net_pnl_cny']) for b in detail['batches']),Decimal(0))==pnl
                assert r['state']=='RESOLVED_V96_REVIEWED_NO_SALE_CLASSIFICATION'
                assert dec(r['net_pnl_cny'])==pnl and r['net_return']==float(pnl/200000) and r['sleeve_positive']==(pnl>0)
                totals['newly_resolved']+=1;changed.append(identity)
            else:
                assert r['state']==old['state'] and r['net_return'] is r['net_pnl_cny'] is r['sleeve_positive'] is None
            totals['resolved' if resolved else 'unresolved_mature']+=1
            proof_rows.extend([{**identity,**p} for p in explained])
            for u in remaining:gaps.append(dict(**identity,stage='SOURCE_INPUT',**u))
            if r['first_interruption']:
                u=r['first_interruption'];gaps.append(dict(**identity,stage='ACCOUNT_INTERRUPTION',date=u['date'],symbol=u.get('symbol',''),reason=u['reason']))
            for lot in detail['physical_lots']:
                if lot['quantity']:gaps.append(dict(**identity,stage='UNSOLD_POSITION',date=r['end_date'],symbol=lot['symbol'],reason='POSITION_RETAINED',quantity=lot['quantity']))
            if any(not c['active'] or not c['paid'] or c['remaining_qty'] or dec(c['locked_tax'])!=dec(c['tax_paid']) for c in detail['claims']):
                gaps.append(dict(**identity,stage='UNSETTLED_RIGHT_OR_TAX',date=r['end_date'],symbol='',reason='KNOWN_CLAIM_OPEN'))
            if totals['cases']%1200==0:print(dict(cases=totals['cases']),flush=True)
        assert next(parent,None) is next(current,None) is None
    assert results==published and totals['cases']==summary['case_records']==6030 and totals['mature']==6021 and totals['immature']==9
    for k in ['newly_resolved','reclassified_unknown_inputs']:assert totals[k]==summary[k if k!='newly_resolved' else 'newly_resolved_cases']
    frame=pd.DataFrame(results);years=[]
    assert [c['slippage_bps'] for c in summary['comparisons']]==[5,10,20]
    for c in summary['comparisons']:
        panel=frame[frame.slippage_bps.eq(c['slippage_bps'])].pivot(index='signal_date',columns='model',values='net_return').reindex(columns=MODELS)
        common=panel.dropna();assert len(panel)==c['scheduled_cohorts']==670 and len(common)==c['common_resolved_cohorts']
        assert c['unresolved_or_immature_cohorts']==670-len(common) and c['complete_case_means_are_conditional_not_full_period'] is True
        for model in MODELS:
            assert abs(c['conditional_mean_net_returns'][model]-common[model].mean())<1e-15
            assert c['conditional_positive_sleeve_frequencies'][model]==common[model].gt(0).mean()
        for key,value in c['conditional_mean_paired_differences'].items():
            a,b=key.split('__minus__');assert abs(value-(common[a]-common[b]).mean())<1e-15
        for key in ['full_period_mean_net_returns','continuous_account_return','statistical_significance','qualified_win_rate']:assert c[key] is None
        for year,g in panel.groupby(panel.index.str[:4]):years.append(dict(year=year,slippage_bps=c['slippage_bps'],scheduled=len(g),common_resolved=len(g.dropna())))
    for key in ['new_http_requests','account_replays','new_fills','new_model_fits','unseen_return_samples']:assert summary[key]==0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None and summary['model_promoted'] is False
    for name,rows in [('ordered_gap_queue.csv',gaps),('new_no_sale_explanations.csv',proof_rows),('coverage_by_year.csv',years)]:
        df=pd.DataFrame(rows)
        if 'date' in df:df=df.sort_values(['date','signal_date','symbol','model','slippage_bps'])
        df.to_csv(public/name,index=False,mode='x')
    receipt=dict(status='PASS_RELATIVE_SOURCE_BOUND_AND_ALL_ORIGINAL_ECONOMIC_TRACES',verified_at=datetime.now(timezone.utc).isoformat(),
        auditor_sha256=sha(Path(__file__)),audit_protocol_sha256=sha(ROOT/audit_protocol),protocol_sha256=sha(ROOT/protocol),summary_sha256=sha(public/'summary.json'),
        totals=dict(totals),source_documents=2,source_pages=2,source_quotes=3,images_pixel_identical=2,negative_bound_controls_passed=3,
        imports_classifier_or_executor=False,new_http_requests=0,account_replays=0,qualified_win_rate=None,whole_history_net_metrics=None,
        model_promoted=False,changed_case_identities=changed,output_sha256={name:sha(public/name) for name in ['ordered_gap_queue.csv','new_no_sale_explanations.csv','coverage_by_year.csv']})
    write(public/'verification.json',receipt);print(json.dumps(receipt,ensure_ascii=False))


if __name__=='__main__':
    def offline(*args,**kwargs):raise AssertionError('Audit is offline')
    with patch.object(socket.socket,'connect',offline),patch.object(socket.socket,'connect_ex',offline),patch.object(socket,'getaddrinfo',offline):verify(*sys.argv[1:])
