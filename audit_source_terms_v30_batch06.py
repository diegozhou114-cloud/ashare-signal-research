"""Independent PDF-based batch06 audit, without recorder/validator/publisher imports.

The same agent runs this separate path; it is not external or broker review.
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

PUB=ROOT/'reports_v3/asr_v30/batch06'
FREEZE='2e3da91'
BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def joined(doc):
    return norm(''.join(re.sub(r'(?m)^\s*(?:-\s*)?\d+(?:\s*-)?\s*$','',p['text']) for p in doc['pages']))


def cash_units(s):
    matches=re.findall(r'每10股派(?:发(?:现金(?:红利)?)?)?(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币)?(?:现金)?\(含税',s)
    matches+=re.findall(r'每10股送\d+(?:\.\d+)?股、派发现金(\d+(?:\.\d+)?)元\(含税',s)
    return [(10,a) for a in matches]


def negatives(s):
    return bool(re.search(r'不送(?:股|红股)|送红股0股',s)),bool(re.search(r'不(?:以|进行)(?:资本)?公积金转增股本|资本公积金不转增股本',s))


def source_dates(doc,original):
    s=joined(doc)
    # Stop at the end of the complete depository payment sentence, before B shares.
    clauses=re.findall(r'(?:本公司|公司)此次委托中国.*?深圳分公司代派的(?:A股股东|A股)?(?:现金红利|股息)将于(.*?)直接划入其资金账户[。.]',s)
    assert len(clauses)==1,('Complete A payment clause',original['index'])
    ds=re.findall(r'(\d{4})年(\d+)月(\d+)日',clauses[0]);assert len(ds)==1
    assert '托管' in clauses[0]
    return date(*map(int,ds[0])).isoformat()


def source_values(doc,original):
    s=joined(doc);cash={D(a)/u for u,a in cash_units(s)}
    assert len(cash)==1,('Cash ambiguity',original['index'],cash)
    zero_bonus,zero_transfer=negatives(s)
    bonus={D(a)/10 for a in re.findall(r'每10股送(\d+(?:\.\d+)?)股',s)}
    transfer={D(a)/10 for a in re.findall(r'以资本公积金向全体股东每10股转增(\d+(?:\.\d+)?)股',s)}
    assert len(bonus)<=1 and len(transfer)<=1
    result=dict(zip(RATIOS,[cash.pop(),bonus.pop() if bonus else D(0) if zero_bonus else None,transfer.pop() if transfer else D(0) if zero_transfer else None]))
    result[CLOCKS[0]]=source_dates(doc,original)
    for key,marker in [(CLOCKS[1],r'本次所送\(转\)股于(\d{4})年(\d+)月(\d+)日直接记入股东证券账户'),(CLOCKS[2],r'本次所送\(转\)的无限售条件流通股的起始交易日为(\d{4})年(\d+)月(\d+)日')]:
        m=re.search(marker,s)
        if m:result[key]=date(*map(int,m.groups())).isoformat()
    return result


def source_tax(doc,original,gross):
    s=joined(doc)
    marker=re.search(r'持有[^;。]*?无限售流通股的个人',s);assert marker
    # Prefer the specific unrestricted category over preceding general/QFII net cash.
    body=re.split(r';(?:持有|A股持有|对于)|B股非居民企业',s[marker.end():],1)[0]
    m=re.search(r'先按每10股派(\d+(?:\.\d+)?)元',body)
    assert m or '暂不扣缴个人所得税' in body
    amount=m[1] if m else None
    assert '先进先出' in s and '以投资者证券账户为单位计算持股期限' in s
    supplements=re.findall(r'每10股补缴税款(\d+(?:\.\d+)?)元',s);assert len(supplements)==2
    assert '持股1个月(含1个月)以内' in s and '持股1个月以上至1年(含1年)' in s
    long=re.search(r'持股超过1年的,(不需(?:要)?补缴税款)',s);assert long
    units=dict(unit_shares=10,literal_amounts=dict(zip(BANDS,supplements+[None])),over_one_year_clause=long[1])
    initial=dict(unit_shares=10,literal_amount=amount) if amount else None
    # Never infer a mixed stock/cash tax denominator from the cash dividend alone.
    if re.search(r'每10股送[1-9\d.]+股',s):
        return initial,None,'UNKNOWN_MIXED_CASH_AND_BONUS_TAX_BASE',units,None,'UNKNOWN_MIXED_CASH_AND_BONUS_TAX_BASE'
    upfront=(gross-D(amount)/10)/gross if amount else D(0)
    basis='DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if amount else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    if re.search(r'以资本公积金向全体股东每10股转增[1-9\d.]+股',s):
        return initial,upfront,basis,units,None,'UNKNOWN_CASH_AND_CAPITAL_TRANSFER_TAX_SCOPE'
    rates=dict(zip(BANDS,[str(upfront+D(a)/10/gross) for a in supplements]+[str(upfront)]))
    return initial,upfront,basis,units,rates,'DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT'


def verify_semantics(e,original):
    assert all(e[k]==original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    docs={d['announcement_id']:d for d in original['documents']};ident=e['implementation_source_id'];i=e['index']
    assert ident==e['source_id'] and docs[ident]['source_role']=='IMPLEMENTATION'
    doc=docs[ident];facts=source_values(doc,original);complete=all(facts[k]==0 for k in RATIOS[1:])
    for name in RATIOS+CLOCKS:
        f=e['fields'][name];value=facts.get(name)
        if name in CLOCKS[1:] and complete:
            assert f['value'] is None and f['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES'
            assert f['evidence'] and negatives(quote_text(f['evidence'],docs))==(True,True)
            assert all(q['announcement_id']==ident for q in f['evidence']);continue
        if value is None:
            assert f['value'] is None and f['status']=='UNKNOWN' and f['evidence']==[] and f['reason'];continue
        assert (D(f['value'])==value if name in RATIOS else f['value']==value),(i,name,value)
        assert f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
        assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
        clause=quote_text(f['evidence'],docs)
        if name==RATIOS[0]:assert cash_units(clause)==[(f['unit_shares'],f['literal_amount'])] and D(f['literal_amount'])/f['unit_shares']==value and f['method']=='EXPLICIT_PER_UNIT'
        elif name in RATIOS and value==0:
            assert negatives(clause)[RATIOS.index(name)-1] and f['method']=='EXPLICIT_NEGATIVE'
            assert (f['value'],f['unit_shares'],f['literal_amount'])==('0',1,'0')
            assert '本次实施' in joined(doc) and '一致' in joined(doc)
        elif name in RATIOS:
            pattern=r'每10股送(\d+(?:\.\d+)?)股' if name==RATIOS[1] else r'以资本公积金向全体股东每10股转增(\d+(?:\.\d+)?)股'
            assert re.findall(pattern,clause)==[f['literal_amount']]
            assert f['unit_shares']==10 and D(f['literal_amount'])/10==value and f['method']=='EXPLICIT_PER_UNIT'
        else:
            assert f['method']=='EXPLICIT_SOURCE_CLAUSE'
            if name==CLOCKS[0]:assert source_dates(dict(pages=[dict(text=clause)]),original)==value
            else:
                assert ('直接记入股东证券账户' if name==CLOCKS[1] else '起始交易日') in clause
                ds=re.findall(r'(\d{4})年(\d+)月(\d+)日',clause);assert len(ds)==1 and date(*map(int,ds[0])).isoformat()==value
    t=e['tax_terms'];initial,upfront,basis,supp,rates,final_basis=source_tax(doc,original,facts[RATIOS[0]])
    assert t['source_id']==ident and t['investor_scope']=='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    assert t['evidence'] and all(q['announcement_id']==ident for q in t['evidence'])
    quote_text(t['evidence'],docs)
    assert [norm(q['quote']) for q in t['evidence']]==[norm(p['text']) for p in doc['pages']]
    assert t['initial_net_cash_announced_units']==initial
    assert t['initial_net_cash_per_share_announced']==(str(D(initial['literal_amount'])/10) if initial else None)
    assert (t['initial_withholding_rate'] is None if upfront is None else D(t['initial_withholding_rate'])==upfront)
    assert t['initial_withholding_basis']==basis and t['final_rates_basis']==final_basis
    assert t['supplement_announced_units']==supp
    assert t['supplement_per_share_announced']=={k:str(D(v)/10) if v is not None else '0' for k,v in supp['literal_amounts'].items()}
    if rates is None:assert t['final_rates'] is None
    else:assert set(t['final_rates'])==set(BANDS) and all(D(t['final_rates'][k])==D(v) for k,v in rates.items())
    assert t['account_tax_deduction_verified'] is False and t['capital_transfer_tax_status']=='UNKNOWN'
    assert t['initial_net_cash_evidence']==t['capital_transfer_tax_evidence']==[]
    assert t['final_net_cash_per_share_announced'] is t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None
    expected={133:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.096988'),('OTHER_SHARE_CLASS_HKD_EX_PRICE','0.111000')],
      139:[('UNREMOVED_STOCK_CONNECT_TEMPLATE_NOT_ELIGIBILITY','请上市公司根据自身是否属于深股通标的证券')],
      140:[('OTHER_SHARE_CLASS_FX_NOT_A_SHARE_CASH','0.87150')],148:[('OTHER_SHARE_CLASS_FX_NOT_A_SHARE_CASH','0.8433')],
      152:[('GENERAL_NET_NOT_SPECIFIC_UNRESTRICTED_PERSONAL_INITIAL','0.18')],
      153:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.109565'),('CONVERTIBLE_CONVERSION_PRICE_NOT_DIVIDEND','8.09/7.98'),('OPTION_EXERCISE_PRICE_NOT_ACCOUNT_EXECUTION','6.12/6.01')]}.get(i,[])
    assert [(r['role'],r['value']) for r in e['excluded_roles']]==expected
    for r in e['excluded_roles']:
        s=quote_text(r['evidence'],docs);assert all(v in s for v in r['value'].split('/')) and all(q['announcement_id']==ident for q in r['evidence'])
        if 'DILUTED' in r['role']:assert '除权' in s and '总股本' in s
        elif 'SHARE_CLASS' in r['role']:assert 'B股' in s and '港币' in s
        elif 'CONVERTIBLE' in r['role']:assert '转股价格' in s
        elif 'OPTION' in r['role']:assert '行权价格' in s
        elif 'TEMPLATE' in r['role']:assert '保留或删除该类投资者' in s
        else:assert '先按每10股派0.19元' in s
    assert e['source_corrections']==[]
    if i==144:
        assert len(e['source_conflicts'])==1 and e['source_conflicts'][0]['kind']=='BONUS_VERSUS_TRANSFER_WORDING_UNRESOLVED'
        s=quote_text(e['source_conflicts'][0]['evidence'],docs)
        assert all(v in s for v in ['每10股送0.5股','资本公积金不转增股本','此次转增的股份','本次转增股份的无限售流通股上市日','资本公积金转增股本前'])
    else:assert e['source_conflicts']==[]
    if i in [144,145]:
        s=quote_text(e['allocation_rounding_evidence'],docs)
        assert all(v in s for v in ['不足1股','尾数由大到小','由系统随机排序派发'])
    else:assert e['allocation_rounding_evidence']==[]
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    assert e['visual_reviewed'] is e['all_associated_documents_reviewed'] is True and e['review_notes']
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:assert e[k] is False


def verify_progress(spec,review,actual,summary):
    previous='reports_v3/asr_v30/batch05/term_review_progress.json'
    expected=deepcopy(load(previous));chosen={e['index']:e for e in review['events']}
    for r in expected:
        if r['index'] not in chosen:continue
        e=chosen[r['index']];assert r['review_state']=='UNREVIEWED'
        r.update(review_state='ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS',
            source_verified_ratios={k:e['fields'][k]['value'] for k in RATIOS},source_review='reports_v3/asr_v30/batch06/source_review.json')
    assert actual==expected and len(actual)==len({r['index'] for r in actual})==216
    catalog=load(spec['event_file'])
    assert [[r[k] for k in ['index','symbol','ex_date']] for r in actual]==[[r[k] for k in ['index','symbol','ex_date']] for r in catalog]
    assert all(r[k] is False for r in actual for k in ['settlement_pass','account_allocation_verified','books_posted'])
    assert summary['prior_progress']==previous
    assert summary['cumulative_review_states']==dict(Counter(r['review_state'] for r in actual))=={'PARTIAL_SOURCE_FIELDS':137,'ISSUER_TERMS_COMPLETE':21,'UNREVIEWED':58}
    assert summary['cumulative_reviewed_events']==sum(r['review_state']!='UNREVIEWED' for r in actual)==158
    assert summary['cumulative_source_verified_ratio_fields']==sum(v is not None for r in actual for v in r['source_verified_ratios'].values())==243
    assert summary['registered178_reviewed']==120 and summary['registered178_remaining']==58 and summary['full_event_terms_remaining']==195
    assert summary['full178_review_complete'] is summary['full216_review_complete'] is False
    cases=load('reports_v3/asr_v25/cases.json');assert len(cases)==770
    selected=[c for c in cases if c['event_index'] in chosen]
    full=[c for c in selected if chosen[c['event_index']]['issuer_terms_complete']]
    assert summary['batch_associations']==len(selected)==72
    assert summary['batch_associations_by_model']==dict(Counter(c['model'] for c in selected))=={'asr':60,'ridge':12}
    assert summary['batch_issuer_complete_associations']==len(full)==18
    assert summary['batch_issuer_complete_associations_by_model']==dict(Counter(c['model'] for c in full))=={'asr':18}
    assert (summary['total_scope_events'],summary['total_scope_associations'],summary['total_scope_asr_associations'])==(216,770,630)
    assert (summary['full_coverage_observed_events'],summary['full_coverage_associations'])==(662,2038)
    assert summary['capital_cny']==200000 and summary['short_term_cap_fraction']==1.0
    assert summary['new_settlement_passes']==summary['original_overdue_batches_closed']==0
    assert summary['qualified_win_rate'] is summary['real_settlement_error_cny'] is None
    assert all(summary[k] is False for k in ['new_pnl_computed','model_retrained','new_market_backtest','win_rate_improvement_proven'])
    assert summary['network_requests']==0 and summary['coverage_unchanged'] is True
    for p,digest in summary['output_sha256'].items():assert sha(ROOT/p)==digest


def audit():
    spec=load('research/asr_v30_remaining_source_terms.json');contract=load('research/asr_v30_batch06_result_contract.json')
    groups=[(spec['frozen_sha256'],None),(contract['prior_release_files_sha256'],contract['previous_release_commit']),(contract['files_sha256'],FREEZE)]
    for files,commit in groups:
        for p,digest in files.items():
            assert sha(ROOT/p)==digest,p
            if commit:assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)
    for commit,p in [('0b6d8e7','research/asr_v30_remaining_source_terms.json'),(FREEZE,'research/asr_v30_batch06_result_contract.json')]:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)
    pack=load('reports_v3/asr_v30/batch06/visual_pack.json');review=load('reports_v3/asr_v30/batch06/source_review.json')
    sheets=load('reports_v3/asr_v30/batch06/reading_sheets.json');summary=load('reports_v3/asr_v30/batch06/summary.json')
    assert [e['index'] for e in pack]==[e['index'] for e in review['events']]==spec['batches'][5]['event_indices']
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
    assert documents==review['readable_pdfs_reviewed']==summary['batch_documents']==review['associated_documents']==20
    assert review['unreadable_documents']==0 and review['all_associated_documents_reviewed'] is True
    assert pages==summary['batch_pages_visually_reviewed']==59 and len(sheets)==summary['batch_reading_sheets']==20
    for keys,key in [(RATIOS,'batch_ratio_fields_verified'),(CLOCKS,'batch_clock_fields_verified')]:
        assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in keys)==summary[key]==(38 if keys==RATIOS else 22)
    assert sum(e['issuer_terms_complete'] for e in review['events'])==summary['batch_issuer_complete_events']==6
    assert review['visual_pack_sha256']==sha(PUB/'visual_pack.json') and review['reading_sheets_sha256']==sha(PUB/'reading_sheets.json')
    assert review['status']==summary['status']=='PAPER_ONLY_BLOCKED' and review['network_requests']==0 and review['qualified_win_rate'] is None
    assert review['full178_review_complete'] is review['full216_review_complete'] is review['new_pnl_computed'] is False
    verify_progress(spec,review,load('reports_v3/asr_v30/batch06/term_review_progress.json'),summary)
    tests=load('reports_v3/asr_v30/batch06/test_results.json')
    assert tests['modules']==load('reports_v3/asr_v30/batch05/test_results.json')['modules']+['test_source_terms_v30_batch06']
    assert tests['passed'] and tests['model_unchanged'] and tests['network_requests']==0 and tests['tests_run']==summary['regression_tests']==761
    assert sha(ROOT/spec['coverage_file'])==summary['coverage_sha256']=='90022fda12be6d59e058b717af1215ae1b58386b296b0c290dad99c69dd32c86'
    assert sha(ROOT/'models_v3/bundle.joblib')==summary['model_bundle_sha256']==tests['model_hash_before']==tests['model_hash_after']
    return dict(status='PASS_BATCH06_SOURCE_TERMS_NOT_SETTLEMENT',audited_at=datetime.now(timezone.utc).isoformat(),
        independent_code_path=True,external_reviewer=False,full216_progress_verified=True,
        source_registration_commit='0b6d8e7',source_result_freeze_commit=FREEZE,previous_release_commit=contract['previous_release_commit'],
        frozen_old_files_verified=len(spec['frozen_sha256']),previous_release_files_verified=len(contract['prior_release_files_sha256']),frozen_new_files_verified=len(contract['files_sha256']),
        events=20,associated_documents=20,readable_pdfs=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        full_pages_reextracted_and_rerendered=pages,sheets_reassembled=len(sheets),batch_ratio_fields_verified=38,batch_clock_fields_verified=22,new_issuer_complete_events=6,
        cumulative_reviewed_events=158,cumulative_issuer_complete_events=21,cumulative_partial_events=137,cumulative_unreviewed_events=58,cumulative_ratio_fields_verified=243,
        full_event_terms_remaining=195,registered178_remaining=58,full178_review_complete=False,new_settlement_passes=0,
        new_pnl_computed=False,real_settlement_error_cny=None,qualified_win_rate=None,network_requests=0,coverage_unchanged=True,model_unchanged=True,
        audit_source_sha256=sha(Path(__file__)),result_contract_sha256=sha(ROOT/'research/asr_v30_batch06_result_contract.json'))


if __name__=='__main__':
    if (PUB/'evidence_audit.json').exists():raise ValueError('Do not overwrite an audit receipt')
    try:result=audit()
    except Exception:
        with (PUB/('audit_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(),audit_source_sha256=sha(Path(__file__))),f,ensure_ascii=False,indent=2);f.write('\n')
        raise
    with (PUB/'evidence_audit.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(result)
