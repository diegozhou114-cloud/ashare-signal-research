"""Independent batch05 audit; source PDFs are read again after result freeze.

This path imports neither recorder, production validator nor publisher. The
reviewer is the same agent, not an external reviewer or a broker custodian.
"""
from collections import Counter
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal as D
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import time
import traceback
import unicodedata

import pymupdf
from pypdf import PdfReader
from audit_source_terms_v30_batch01 import ROOT, RATIOS, CLOCKS, sha, load, norm, quote_text, Image

PUB=ROOT/'reports_v3/asr_v30/batch05'
FREEZE='6a4c60e'
BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def joined(doc):
    # Strip only full-line page counters; quotes still keep their original offsets.
    return norm(''.join(re.sub(r'(?m)^\s*\d+\s*$','',p['text']) for p in doc['pages']))


def cash_units(s):
    return [(int(u or 1),a) for u,a in re.findall(r'每(10|1)?股派(?:发(?:现金(?:红利|股利)?)?)?(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币现金)?[。.]?\(含税',s)]


def negatives(s):
    return bool(re.search(r'不送(?:股|红股)',s)),bool(re.search(r'不(?:以|进行)(?:资本)?公积金转增股本',s))


def source_dates(doc,original):
    if original['symbol'].startswith('sh'):
        rows=[]
        for p in doc['pages']:
            for line in unicodedata.normalize('NFKC',p['text']).splitlines():
                if not re.match(r'\s*A股\s*\d{4}/',line):continue
                ds=[date(*map(int,s.split('/'))).isoformat() for s in re.findall(r'\d{4}/\d{1,2}/\d{1,2}',line)]
                assert len(ds)==3 and ds[:2]==[original['record_date'],original['ex_date']]
                rows.append(ds[-1])
        assert rows and len(set(rows))==1
        return rows[0]
    s=joined(doc)
    m=re.search(r'(?:本公司|公司)此次委托中国结算深圳分公司代派的(?:A股股东)?(?:现金红利|红利)将于(\d{4})年(\d+)月(\d+)日通过(?:A股)?股东托管证券公司\(或其[他它]托管机构\)直接划入其资金账户',s)
    assert m,('A-share payment sentence',original['index'])
    return date(*map(int,m.groups())).isoformat()


def source_values(doc,original):
    s=joined(doc);cash={D(a)/u for u,a in cash_units(s)}
    assert len(cash)==1,('Cash clause ambiguity',original['index'],cash)
    bonus,transfer=negatives(s)
    assert not re.search(r'每(?:10|1)?股(?:送|转增)(?:红股)?\d+(?:\.\d+)?股',s)
    return dict(zip(RATIOS,[cash.pop(),D(0) if bonus else None,D(0) if transfer else None]))|{CLOCKS[0]:source_dates(doc,original)}


def source_tax(doc,original,gross):
    s=joined(doc)
    if original['symbol'].startswith('sh'):
        block=s.split('扣税说明',1)[1].split('(2)',1)[0]
        assert '自然人股东' in block and '无限售条件流通股' in block
        assert re.search(r'暂不(?:代扣代缴|扣缴)(?:个人)?所得税',block)
        assert all(re.search(r'实际税负为(?:股息红利所得的)?'+v+'%',block) for v in ['20','10'])
        assert '1个月以内' in block and '1个月以上至1年' in block and re.search(r'暂免征(?:收)?个人所得税',block)
        amounts=set(re.findall(r'(?:每股(?:实际)?派发现金红利(?:人民币)?|实际每股派发现金红利人民币)(\d+(?:\.\d+)?)元',block))
        assert len(amounts)<=1
        initial=dict(unit_shares=1,literal_amount=amounts.pop()) if amounts else None
        return initial,D(0),'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',None,dict(zip(BANDS,['0.2','0.1','0']))
    # Keep the account-tax FIFO note separate from investor-category cash amounts.
    s=re.sub(r'中国长城科技集团股份有限公司2022-051号公告第2页共3页','',s)
    marker=re.search(r'持有(?:非股改、非(?:新股|首发)限售股及|首发后限售股、股权激励限售股及)无限售流通股的个人',s)
    assert marker
    body=s[marker.end():]
    # Initial personal payment appears before any fund, non-resident or B-share clause.
    body=re.split(r';持有|;对于|B股非居民企业',body,1)[0]
    m=re.search(r'先按每10股派(\d+(?:\.\d+)?)元',body)
    initial=dict(unit_shares=10,literal_amount=m[1]) if m else None
    upfront=(gross-D(m[1])/10)/gross if m else D(0)
    assert m or '暂不扣缴个人所得税' in body
    assert '先进先出' in s and '以投资者证券账户为单位计算持股期限' in s
    small=re.search(r'持股1个月\(含1个月\)以内,每10股补缴税款(\d+(?:\.\d+)?)元',s)
    medium=re.search(r'持股1个月以上至1年\(含1年\)的,每10股补缴税款(\d+(?:\.\d+)?)元',s)
    assert small and medium and '持股超过1年的,不需补缴税款' in s
    units=dict(unit_shares=10,literal_amounts=dict(zip(BANDS,[small[1],medium[1],None])),over_one_year_clause='不需补缴税款')
    rates=dict(zip(BANDS,[str(upfront+D(small[1])/10/gross),str(upfront+D(medium[1])/10/gross),str(upfront)]))
    return initial,upfront,'DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if m else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',units,rates


def verify_semantics(e,original):
    assert all(e[k]==original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    docs={d['announcement_id']:d for d in original['documents']};ident=e['implementation_source_id'];i=e['index']
    assert ident==e['source_id'] and docs[ident]['source_role']=='IMPLEMENTATION'
    facts=source_values(docs[ident],original)
    complete=all(facts[k]==0 for k in RATIOS[1:])
    for name in RATIOS+CLOCKS:
        f=e['fields'][name];value=facts.get(name)
        if name in CLOCKS[1:] and complete:
            assert f['value'] is None and f['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES'
            assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
            assert negatives(quote_text(f['evidence'],docs))==(True,True)
            continue
        if value is None:
            assert f['value'] is None and f['status']=='UNKNOWN' and f['evidence']==[] and f['reason'];continue
        assert (D(f['value'])==value if name in RATIOS else f['value']==value),(i,name,value)
        assert f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
        assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
        clause=quote_text(f['evidence'],docs)
        if name==RATIOS[0]:
            assert cash_units(clause)==[(f['unit_shares'],f['literal_amount'])]
            assert D(f['literal_amount'])/f['unit_shares']==value and f['method']=='EXPLICIT_PER_UNIT'
        elif name in RATIOS:
            assert negatives(clause)[RATIOS.index(name)-1]
            assert f['method']=='EXPLICIT_NEGATIVE' and (f['value'],f['unit_shares'],f['literal_amount'])==('0',1,'0')
            assert '本次实施的分配方案与' in joined(docs[ident]) or '公司本次仅进行现金红利分配' in clause or '公司2024年度不送红股' in clause
        else:
            assert f['method']=='EXPLICIT_SOURCE_CLAUSE'
            quoted=dict(pages=[dict(text=''.join(q['quote'] for q in f['evidence']))])
            assert source_dates(quoted,original)==value
    t=e['tax_terms'];initial,upfront,basis,supp,rates=source_tax(docs[ident],original,facts[RATIOS[0]])
    assert t['source_id']==ident and t['investor_scope']=='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    assert t['evidence'] and all(q['announcement_id']==ident for q in t['evidence'])
    quote_text(t['evidence'],docs)
    assert [norm(q['quote']) for q in t['evidence']]==[norm(p['text']) for p in docs[ident]['pages']]
    assert t['initial_net_cash_announced_units']==initial
    assert t['initial_net_cash_per_share_announced']==(str(D(initial['literal_amount'])/initial['unit_shares']) if initial else None)
    assert D(t['initial_withholding_rate'])==upfront and t['initial_withholding_basis']==basis
    assert t['supplement_announced_units']==supp
    if supp:
        amounts=supp['literal_amounts'];converted={k:str(D(v)/10) if v is not None else '0' for k,v in amounts.items()}
        assert t['supplement_per_share_announced']==converted
        assert t['final_rates_basis']=='DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT'
    else:
        assert t['supplement_per_share_announced'] is None and t['final_rates_basis']=='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'
    assert set(t['final_rates'])==set(BANDS) and all(D(t['final_rates'][k])==D(v) for k,v in rates.items())
    assert t['account_tax_deduction_verified'] is False
    assert t['initial_net_cash_evidence']==t['capital_transfer_tax_evidence']==[] and t['capital_transfer_tax_status']=='UNKNOWN'
    assert t['final_net_cash_per_share_announced'] is t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None
    expected={109:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.16')],110:[('EARLIER_CONVERTIBLE_STOP_NOT_FINAL_IMPLEMENTATION','111017')],
        111:[('CONVERTIBLE_CONVERSION_PRICE_NOT_DIVIDEND','11.77/11.63')],115:[('FINANCING_PRICE_SUPPLEMENT_NOT_IMPLEMENTATION','9.85/9.82')],
        122:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1689969'),('CONVERTIBLE_STOP_NOT_STOCK_SUSPENSION','127083')],
        123:[('CANCELLED_OWNERSHIP_REPORT_NOT_DIVIDEND_CORRECTION','6,500/6.12%'),('OWNERSHIP_SUPPLEMENT_NOT_DIVIDEND_CORRECTION','6,500/6.12%')],
        127:[('BUYBACK_CAP_NOT_ACCOUNT_EXECUTION','16.00/15.95')]}.get(i,[])
    assert [(r['role'],r['value']) for r in e['excluded_roles']]==expected
    for r in e['excluded_roles']:
        s=quote_text(r['evidence'],docs);assert all(v in s for v in r['value'].split('/'))
        if 'DILUTED' in r['role']:assert '总股本' in s and '除权' in s and all(q['announcement_id']==ident for q in r['evidence'])
        elif 'OWNERSHIP' in r['role']:
            assert all(q['announcement_id']!=ident for q in r['evidence']) and '减持' in s and '简式权益变动报告书' in s
            if r['role'].startswith('CANCELLED'):assert '已取消' in docs[r['evidence'][0]['announcement_id']]['title']
        elif 'STOP' in r['role']:assert '转股' in s and all(q['announcement_id']!=ident for q in r['evidence'])
        elif 'FINANCING' in r['role']:assert '发行底价' in s
        elif 'BUYBACK' in r['role']:assert '回购股份价格上限' in s and '不超过人民币15.95元/股' in s
    assert e['source_conflicts']==e['source_corrections']==e['allocation_rounding_evidence']==[]
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    assert e['visual_reviewed'] is e['all_associated_documents_reviewed'] is True and e['review_notes']
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:assert e[k] is False


def verify_progress(spec,review,actual,summary):
    previous='reports_v3/asr_v30/batch04/term_review_progress.json'
    expected=deepcopy(load(previous));chosen={e['index']:e for e in review['events']}
    for r in expected:
        if r['index'] not in chosen:continue
        e=chosen[r['index']];assert r['review_state']=='UNREVIEWED'
        r.update(review_state='ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS',
            source_verified_ratios={k:e['fields'][k]['value'] for k in RATIOS},source_review='reports_v3/asr_v30/batch05/source_review.json')
    assert actual==expected and len(actual)==len({r['index'] for r in actual})==216
    catalog=load(spec['event_file'])
    assert [[r[k] for k in ['index','symbol','ex_date']] for r in actual]==[[r[k] for k in ['index','symbol','ex_date']] for r in catalog]
    assert all(r[k] is False for r in actual for k in ['settlement_pass','account_allocation_verified','books_posted'])
    assert summary['prior_progress']==previous
    assert summary['cumulative_review_states']==dict(Counter(r['review_state'] for r in actual))=={'PARTIAL_SOURCE_FIELDS':123,'ISSUER_TERMS_COMPLETE':15,'UNREVIEWED':78}
    assert summary['cumulative_reviewed_events']==sum(r['review_state']!='UNREVIEWED' for r in actual)==138
    assert summary['cumulative_source_verified_ratio_fields']==sum(v is not None for r in actual for v in r['source_verified_ratios'].values())==205
    assert summary['registered178_reviewed']==100 and summary['registered178_remaining']==78 and summary['full_event_terms_remaining']==201
    assert summary['full178_review_complete'] is summary['full216_review_complete'] is False
    cases=load('reports_v3/asr_v25/cases.json');assert len(cases)==770
    selected=[c for c in cases if c['event_index'] in chosen]
    full=[c for c in selected if chosen[c['event_index']]['issuer_terms_complete']]
    assert summary['batch_associations']==len(selected)==85
    assert summary['batch_associations_by_model']==dict(Counter(c['model'] for c in selected))=={'asr':58,'ridge':24,'tsp_reversal_adapted':3}
    assert summary['batch_issuer_complete_associations']==len(full)==29
    assert summary['batch_issuer_complete_associations_by_model']==dict(Counter(c['model'] for c in full))=={'asr':20,'ridge':9}
    assert (summary['total_scope_events'],summary['total_scope_associations'],summary['total_scope_asr_associations'])==(216,770,630)
    assert (summary['full_coverage_observed_events'],summary['full_coverage_associations'])==(662,2038)
    assert summary['capital_cny']==200000 and summary['short_term_cap_fraction']==1.0
    assert summary['new_settlement_passes']==summary['original_overdue_batches_closed']==0
    assert summary['qualified_win_rate'] is summary['real_settlement_error_cny'] is None
    assert all(summary[k] is False for k in ['new_pnl_computed','model_retrained','new_market_backtest','win_rate_improvement_proven'])
    assert summary['network_requests']==0 and summary['coverage_unchanged'] is True
    for p,digest in summary['output_sha256'].items():assert sha(ROOT/p)==digest


def audit():
    spec=load('research/asr_v30_remaining_source_terms.json');contract=load('research/asr_v30_batch05_result_contract.json')
    groups=[(spec['frozen_sha256'],None),(contract['prior_release_files_sha256'],contract['previous_release_commit']),(contract['files_sha256'],FREEZE)]
    for files,commit in groups:
        for p,digest in files.items():
            assert sha(ROOT/p)==digest,p
            if commit:assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)
    for commit,p in [('0b6d8e7','research/asr_v30_remaining_source_terms.json'),(FREEZE,'research/asr_v30_batch05_result_contract.json')]:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)
    pack=load('reports_v3/asr_v30/batch05/visual_pack.json');review=load('reports_v3/asr_v30/batch05/source_review.json')
    sheets=load('reports_v3/asr_v30/batch05/reading_sheets.json');summary=load('reports_v3/asr_v30/batch05/summary.json')
    assert [e['index'] for e in pack]==[e['index'] for e in review['events']]==spec['batches'][4]['event_indices']
    sources={d['announcement_id']:d for d in load(spec['document_file'])};events={e['index']:e for e in load(spec['event_file'])}
    pages=documents=0
    for original,event in zip(pack,review['events']):
        source=events[original['index']]
        assert all(original[k]==source[k] for k in ['index','symbol','record_date','ex_date','source_id'])
        assert original['visual_reviewed'] is False
        assert [d['announcement_id'] for d in original['documents']]==source['document_ids'];flat=[]
        for doc in original['documents']:
            d=sources[doc['announcement_id']];documents+=1
            assert all(doc[k]==d[k] for k in ['title','source_role','source_file','source_sha256'])
            assert sha(ROOT/doc['source_file'])==doc['source_sha256']
            texts=[p.extract_text() or '' for p in PdfReader(ROOT/doc['source_file']).pages]
            assert texts==load(d['text_file'])['pages']==[p['text'] for p in doc['pages']]
            with pymupdf.open(ROOT/doc['source_file']) as pdf:
                assert len(pdf)==len(texts)
                for n,p in enumerate(doc['pages']):
                    assert p['page']==n+1 and hashlib.sha256(texts[n].encode()).hexdigest()==p['text_sha256']
                    rendered=pdf[n].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).tobytes('png')
                    assert hashlib.sha256(rendered).hexdigest()==sha(ROOT/p['image_file'])==p['image_sha256']
                    flat.append({k:p[k] for k in ['page','image_file','image_sha256']}|dict(announcement_id=doc['announcement_id']));pages+=1
        selected=[s for s in sheets if s['index']==original['index']]
        assert event['reading_sheets']==selected and [p for s in selected for p in s['pages']]==flat
        verify_semantics(event,original)
    for s in sheets:
        images=[Image.open(ROOT/p['image_file']).convert('RGB') for p in s['pages']]
        w,h=max(im.width for im in images),max(im.height for im in images)
        canvas=Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
        for n,im in enumerate(images):canvas.paste(im,((n%2)*w,(n//2)*h))
        buf=io.BytesIO();canvas.save(buf,format='PNG')
        assert hashlib.sha256(buf.getvalue()).hexdigest()==sha(ROOT/s['image_file'])==s['image_sha256']
    assert len(pack)==summary['batch_events']==20
    assert documents==review['readable_pdfs_reviewed']==summary['batch_documents']==review['associated_documents']==26
    assert review['unreadable_documents']==0 and review['all_associated_documents_reviewed'] is True
    assert pages==summary['batch_pages_visually_reviewed']==89 and len(sheets)==summary['batch_reading_sheets']==29
    for keys,key in [(RATIOS,'batch_ratio_fields_verified'),(CLOCKS,'batch_clock_fields_verified')]:
        assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in keys)==summary[key]==(35 if keys==RATIOS else 20)
    assert sum(e['issuer_terms_complete'] for e in review['events'])==summary['batch_issuer_complete_events']==7
    assert review['visual_pack_sha256']==sha(PUB/'visual_pack.json') and review['reading_sheets_sha256']==sha(PUB/'reading_sheets.json')
    assert review['status']==summary['status']=='PAPER_ONLY_BLOCKED' and review['network_requests']==0 and review['qualified_win_rate'] is None
    assert review['full178_review_complete'] is review['full216_review_complete'] is review['new_pnl_computed'] is False
    verify_progress(spec,review,load('reports_v3/asr_v30/batch05/term_review_progress.json'),summary)
    tests=load('reports_v3/asr_v30/batch05/test_results.json')
    assert tests['modules']==load('reports_v3/asr_v30/batch04/test_results.json')['modules']+['test_source_terms_v30_batch05']
    assert tests['passed'] and tests['model_unchanged'] and tests['network_requests']==0 and tests['tests_run']==summary['regression_tests']==723
    assert sha(ROOT/spec['coverage_file'])==summary['coverage_sha256']=='90022fda12be6d59e058b717af1215ae1b58386b296b0c290dad99c69dd32c86'
    assert sha(ROOT/'models_v3/bundle.joblib')==summary['model_bundle_sha256']==tests['model_hash_before']==tests['model_hash_after']
    return dict(status='PASS_BATCH05_SOURCE_TERMS_NOT_SETTLEMENT',audited_at=datetime.now(timezone.utc).isoformat(),
        independent_code_path=True,external_reviewer=False,full216_progress_verified=True,
        source_registration_commit='0b6d8e7',source_result_freeze_commit=FREEZE,previous_release_commit=contract['previous_release_commit'],
        frozen_old_files_verified=len(spec['frozen_sha256']),previous_release_files_verified=len(contract['prior_release_files_sha256']),frozen_new_files_verified=len(contract['files_sha256']),
        events=20,associated_documents=26,readable_pdfs=26,unreadable_documents=0,all_associated_documents_reviewed=True,
        full_pages_reextracted_and_rerendered=pages,sheets_reassembled=len(sheets),batch_ratio_fields_verified=35,batch_clock_fields_verified=20,new_issuer_complete_events=7,
        cumulative_reviewed_events=138,cumulative_issuer_complete_events=15,cumulative_partial_events=123,cumulative_unreviewed_events=78,cumulative_ratio_fields_verified=205,
        full_event_terms_remaining=201,registered178_remaining=78,full178_review_complete=False,new_settlement_passes=0,
        new_pnl_computed=False,real_settlement_error_cny=None,qualified_win_rate=None,network_requests=0,coverage_unchanged=True,model_unchanged=True,
        audit_source_sha256=sha(Path(__file__)),result_contract_sha256=sha(ROOT/'research/asr_v30_batch05_result_contract.json'))


if __name__=='__main__':
    if (PUB/'evidence_audit.json').exists():raise ValueError('Do not overwrite an audit receipt')
    try:result=audit()
    except Exception:
        with (PUB/('audit_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(),audit_source_sha256=sha(Path(__file__))),f,ensure_ascii=False,indent=2);f.write('\n')
        raise
    with (PUB/'evidence_audit.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(result)
