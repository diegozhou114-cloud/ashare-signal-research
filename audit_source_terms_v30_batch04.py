"""Rebuild batch04 from frozen PDFs and all 216 progress rows.

Independent code path by the same agent; does not import recorder, production
semantic validator or publisher. This is not external or account settlement review.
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

PUB=ROOT/'reports_v3/asr_v30/batch04'
FREEZE='14b05c5'
BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def joined(doc):return norm(''.join(p['text'] for p in doc['pages']))


def cash_units(text):
    return [(int(u or 1),a) for u,a in re.findall(r'每(10|1)?股派(?:发|送)现金(?:红利|股利)(?:人民币)?(\d+(?:\.\d+)?)元\(含税\)',text)]


def transfer_units(text):
    return [(int(u or 1),a) for u,a in re.findall(r'每(10|1)?股转增(?:股本)?(\d+(?:\.\d+)?)股',text)]


def source_dates(doc,original):
    rows=[]
    for page in doc['pages']:
        for line in unicodedata.normalize('NFKC',page['text']).splitlines():
            if not re.match(r'\s*A股\s*\d{4}/',line):continue
            ds=[date(*map(int,s.split('/'))).isoformat() for s in re.findall(r'\d{4}/\d{1,2}/\d{1,2}',line)]
            assert len(ds) in [3,4] and ds[:2]==[original['record_date'],original['ex_date']]
            rows.append((ds[-1],None,ds[2] if len(ds)==4 else None))
    assert rows and len(set(rows))==1,('date table ambiguity',original['index'],rows)
    return dict(zip(CLOCKS,rows[0]))


def source_values(doc,original):
    text=joined(doc);cash={D(a)/u for u,a in cash_units(text)}
    capital={D(a)/u for u,a in transfer_units(text)}
    assert len(cash)==1 and len(capital)<=1
    # No unannounced zero or generic direct-credit date is manufactured.
    assert not re.search(r'每(?:10|1)?股(?:送|派送)红股\d',text)
    assert not re.search(r'(?:不送(?:股|红股)|无送股|不转增股本|无送股和转增)',text)
    assert not re.search(r'\d{4}年\d+月\d+日直接记入股东',text)
    return dict(zip(RATIOS,[next(iter(cash)),None,next(iter(capital),None)]))|source_dates(doc,original)


def personal_block(text):
    if '现更正如下' in text:text=text.partition('现更正如下')[2]
    elif '扣税说明' in text:text=text.partition('扣税说明')[2]
    found=re.search(r'(?:\(2\)[、,]?|2\))(?=(?:对于|有限售条件|合格境外机构|香港中央结算))',text)
    block=text[:found.start()] if found else text
    assert '自然人股东' in block or '个人股东' in block
    return block


def source_tax(doc):
    block=personal_block(joined(doc))
    assert any(s in block for s in ['暂不扣缴个人所得税','暂不扣缴所得税','暂不代扣代缴个人所得税'])
    direct={'20','10'}<=set(re.findall(r'实际税(?:负|率)(?:为)?(\d+)%',block))
    if not direct:
        assert '全额计入应纳税所得额' in block and '暂减按50%计入应纳税所得额' in block
        assert '上述所得统一适用20%的税率计征' in block
    assert '1个月以内' in block and '1个月以上至1年' in block
    assert '免征个人所得税' in block or '免征收个人所得税' in block
    first=re.split('具体实际税负|具体税负',block,1)[0]
    # Extract the initial literal before the final holding-age schedule.
    initial=set(re.findall(r'(?:每股(?:实际)?(?:派发|发放)(?:的)?现金(?:股利|红利)(?:为)?(?:人民币)?|现金(?:股利|红利)(?:为)?每股(?:人民币)?)(\d+(?:\.\d+)?)元',first))
    assert len(initial)==1,('personal initial literal',initial)
    tails=block.partition('具体实际税负')[2]
    finals=re.findall(r'每股实际派发现金红利(\d+(?:\.\d+)?)元',tails)
    exempt=bool(re.search(r'本次(?:资本公积)?转增股本不扣税',joined(doc)))
    return dict(block=block,initial=next(iter(initial)),basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES' if direct else 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE',
        rates=dict(zip(BANDS,['0.2','0.1','0'])),finals=finals,capital_exempt=exempt)


def verify_semantics(e,original):
    assert all(e[k]==original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    docs={d['announcement_id']:d for d in original['documents']};ident=e['implementation_source_id'];i=e['index']
    assert ident==original['source_id'] and docs[ident]['source_role']=='IMPLEMENTATION'
    facts=source_values(docs[ident],original)
    for name,value in facts.items():
        f=e['fields'][name]
        assert (D(f['value'])==value if name in RATIOS and value is not None else f['value']==value),(i,name,value)
        if value is None:
            assert f['status']=='UNKNOWN' and f['evidence']==[] and f['reason'];continue
        assert f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
        assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
        clause=quote_text(f['evidence'],docs)
        if name in RATIOS:
            assert f['method']=='EXPLICIT_PER_UNIT'
            units=cash_units(clause) if name==RATIOS[0] else transfer_units(clause)
            if name==RATIOS[2]:assert '资本公积' in clause
            assert units==[(f['unit_shares'],f['literal_amount'])]
            assert D(f['literal_amount'])/f['unit_shares']==value
        else:
            assert f['method']=='EXPLICIT_SOURCE_CLAUSE' and '股份类别股权登记日' in clause
            dummy=dict(pages=[dict(text=''.join(q['quote'] for q in f['evidence']))])
            assert source_dates(dummy,original)[name]==value
    taxid='1208019389' if i==103 else ident;t=e['tax_terms'];tf=source_tax(docs[taxid])
    assert t['source_id']==taxid
    assert t['evidence'] and all(q['announcement_id']==taxid for q in t['evidence'])
    assert personal_block(quote_text(t['evidence'],docs))==tf['block']
    assert t['investor_scope']=='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    assert t['initial_withholding_rate']=='0' and t['initial_withholding_basis']=='EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    assert t['final_rates']==tf['rates'] and t['final_rates_basis']==tf['basis']
    assert t['initial_net_cash_per_share_announced']==tf['initial'] and t['initial_net_cash_evidence']==[]
    assert D(tf['initial'])==facts[RATIOS[0]]
    final=t['final_net_cash_per_share_announced']
    if tf['finals']:
        assert len(tf['finals'])==3 and final==dict(zip(BANDS,tf['finals']))
        assert all(D(v)==facts[RATIOS[0]]*(1-D(tf['rates'][k])) for k,v in final.items())
    else:assert final is None
    assert t['supplement_per_share_announced'] is t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None
    assert t['account_tax_deduction_verified'] is False
    if tf['capital_exempt']:
        assert t['capital_transfer_tax_status']=='NO_TAX_EXPLICIT_ISSUER_STATEMENT'
        qs=t['capital_transfer_tax_evidence'];assert qs and all(q['announcement_id']==taxid for q in qs)
        text=quote_text(qs,docs);assert '溢价' in text and re.search(r'本次(?:资本公积)?转增股本不扣税',text)
    else:assert t['capital_transfer_tax_status']=='UNKNOWN' and t['capital_transfer_tax_evidence']==[]
    expected=[]
    if i in [98,99,106]:expected.append(('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION',{98:'0.47821/0.41843',99:'0.1999/0.3998',106:'0.7983/0.3992'}[i]))
    if i in [93,99,100]:expected.append({93:('INSIDER_SALE_ADJUSTMENT_NOT_ACCOUNT_ALLOCATION','13,050,699.2'),99:('EARLIER_SHARE_BASE_NOTICE_NOT_FINAL_IMPLEMENTATION','101,255,400'),100:('CONVERTIBLE_STOP_NOT_STOCK_SUSPENSION','113616')}[i])
    assert [(r['role'],r['value']) for r in e['excluded_roles']]==expected
    for r in e['excluded_roles']:
        clause=quote_text(r['evidence'],docs);assert all(v in clause for v in r['value'].split('/'))
        if r['role'].startswith('DILUTED'):
            assert all(q['announcement_id']==ident for q in r['evidence']) and '总股本' in clause
        else:
            assert all(q['announcement_id']!=ident for q in r['evidence'])
            assert ('减持' if i==93 else '提示性公告' if i==99 else '停止转股') in clause
    assert e['source_conflicts']==[] and len(e['source_corrections'])==(1 if i==103 else 0)
    if i==103:
        c=e['source_corrections'][0]
        assert c['kind']=='HK_CONNECT_NET_CORRECTED_NOT_PERSONAL_INITIAL'
        assert (c['original_source_id'],c['correction_source_id'])==(ident,taxid)
        assert (c['original_literal'],c['quoted_original_literal'],c['corrected_literal'],c['domestic_person_initial_literal'])==('0.9','0.90','0.45','0.5')
        assert c['correction_publication_time_verified'] is c['applied_to_strategy_signal'] is False
        before,after=joined(docs[taxid]).split('现更正如下',1)
        pattern=r'3\)对于通过沪港通.*?现金红利为(\d+(?:\.\d+)?)元'
        assert re.search(pattern,joined(docs[ident]))[1]==c['original_literal']
        assert re.search(pattern,before)[1]==c['quoted_original_literal'] and re.search(pattern,after)[1]==c['corrected_literal']
        assert '以上更正不改变公司2019年年度权益分派的实施' in after
        proof=quote_text(c['evidence'],docs)
        assert '现更正如下' in proof and '现金红利为0.9元' in proof and '现金红利为0.90元' in proof and '现金红利为0.45元' in proof
    assert e['issuer_terms_complete'] is e['primary_terms_reviewed'] is False
    assert e['all_associated_documents_reviewed'] is e['visual_reviewed'] is True
    assert e['review_notes'] and e['allocation_rounding_evidence']==[]
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:assert e[k] is False


def verify_progress(spec,review,actual,summary):
    expected=deepcopy(load('reports_v3/asr_v30/batch03/term_review_progress.json'));by_index={e['index']:e for e in review['events']}
    for r in expected:
        if r['index'] not in by_index:continue
        e=by_index[r['index']];assert r['review_state']=='UNREVIEWED'
        r.update(review_state='PARTIAL_SOURCE_FIELDS',source_verified_ratios={k:e['fields'][k]['value'] for k in RATIOS},source_review='reports_v3/asr_v30/batch04/source_review.json')
    assert actual==expected and len(actual)==len({r['index'] for r in actual})==216
    source=load(spec['event_file'])
    assert [[r[k] for k in ['index','symbol','ex_date']] for r in actual]==[[r[k] for k in ['index','symbol','ex_date']] for r in source]
    assert all(r[k] is False for r in actual for k in ['settlement_pass','account_allocation_verified','books_posted'])
    assert dict(Counter(r['review_state'] for r in actual))==summary['cumulative_review_states']=={'PARTIAL_SOURCE_FIELDS':110,'ISSUER_TERMS_COMPLETE':8,'UNREVIEWED':98}
    assert summary['prior_progress']=='reports_v3/asr_v30/batch03/term_review_progress.json'
    assert summary['cumulative_reviewed_events']==sum(r['review_state']!='UNREVIEWED' for r in actual)==118
    assert summary['cumulative_source_verified_ratio_fields']==sum(v is not None for r in actual for v in r['source_verified_ratios'].values())==170
    assert summary['full_event_terms_remaining']==208 and summary['registered178_reviewed']==80 and summary['registered178_remaining']==98
    assert summary['full178_review_complete'] is summary['full216_review_complete'] is False
    cases=load('reports_v3/asr_v25/cases.json');assert len(cases)==770
    selected=[c for c in cases if c['event_index'] in by_index]
    assert summary['batch_associations']==len(selected)==65 and summary['batch_associations_by_model']==dict(Counter(c['model'] for c in selected))=={'asr':56,'ridge':9}
    assert summary['batch_issuer_complete_associations']==0 and summary['batch_issuer_complete_associations_by_model']=={}
    assert summary['total_scope_asr_associations']==Counter(c['model'] for c in cases)['asr']==630
    assert (summary['total_scope_events'],summary['total_scope_associations'])==(216,770)
    assert (summary['full_coverage_observed_events'],summary['full_coverage_associations'])==(662,2038)
    assert summary['capital_cny']==200000 and summary['short_term_cap_fraction']==1.0
    assert summary['new_settlement_passes']==summary['original_overdue_batches_closed']==0
    assert summary['qualified_win_rate'] is summary['real_settlement_error_cny'] is None
    assert all(summary[k] is False for k in ['new_pnl_computed','model_retrained','new_market_backtest','win_rate_improvement_proven'])
    assert summary['network_requests']==0 and summary['coverage_unchanged'] is True
    for p,digest in summary['output_sha256'].items():assert sha(ROOT/p)==digest


def audit():
    spec=load('research/asr_v30_remaining_source_terms.json');contract=load('research/asr_v30_batch04_result_contract.json')
    groups=[(spec['frozen_sha256'],None),(contract['prior_release_files_sha256'],contract['previous_release_commit']),(contract['files_sha256'],FREEZE)]
    for files,commit in groups:
        for p,digest in files.items():
            assert sha(ROOT/p)==digest,p
            if commit:assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)
    for commit,p in [('0b6d8e7','research/asr_v30_remaining_source_terms.json'),(FREEZE,'research/asr_v30_batch04_result_contract.json')]:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)
    pack=load('reports_v3/asr_v30/batch04/visual_pack.json');review=load('reports_v3/asr_v30/batch04/source_review.json')
    sheets=load('reports_v3/asr_v30/batch04/reading_sheets.json');summary=load('reports_v3/asr_v30/batch04/summary.json')
    assert [e['index'] for e in pack]==[e['index'] for e in review['events']]==spec['batches'][3]['event_indices']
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
    assert documents==review['readable_pdfs_reviewed']==summary['batch_documents']==review['associated_documents']==24
    assert review['unreadable_documents']==0 and review['all_associated_documents_reviewed'] is True
    assert pages==summary['batch_pages_visually_reviewed']==80 and len(sheets)==summary['batch_reading_sheets']==25
    for keys,key in [(RATIOS,'batch_ratio_fields_verified'),(CLOCKS,'batch_clock_fields_verified')]:
        assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in keys)==summary[key]==26
    assert sum(e['issuer_terms_complete'] for e in review['events'])==summary['batch_issuer_complete_events']==0
    assert review['visual_pack_sha256']==sha(PUB/'visual_pack.json') and review['reading_sheets_sha256']==sha(PUB/'reading_sheets.json')
    assert review['status']==summary['status']=='PAPER_ONLY_BLOCKED' and review['network_requests']==0 and review['qualified_win_rate'] is None
    assert review['full178_review_complete'] is review['full216_review_complete'] is review['new_pnl_computed'] is False
    verify_progress(spec,review,load('reports_v3/asr_v30/batch04/term_review_progress.json'),summary)
    tests=load('reports_v3/asr_v30/batch04/test_results.json')
    assert tests['modules']==load('reports_v3/asr_v30/batch03/test_results.json')['modules']+['test_source_terms_v30_batch04']
    assert tests['passed'] and tests['model_unchanged'] and tests['network_requests']==0 and tests['tests_run']==summary['regression_tests']==691
    assert sha(ROOT/spec['coverage_file'])==summary['coverage_sha256']=='90022fda12be6d59e058b717af1215ae1b58386b296b0c290dad99c69dd32c86'
    assert sha(ROOT/'models_v3/bundle.joblib')==summary['model_bundle_sha256']==tests['model_hash_before']==tests['model_hash_after']
    return dict(status='PASS_BATCH04_SOURCE_TERMS_NOT_SETTLEMENT',audited_at=datetime.now(timezone.utc).isoformat(),
        independent_code_path=True,external_reviewer=False,full216_progress_verified=True,
        source_registration_commit='0b6d8e7',source_result_freeze_commit=FREEZE,previous_release_commit=contract['previous_release_commit'],
        frozen_old_files_verified=len(spec['frozen_sha256']),previous_release_files_verified=len(contract['prior_release_files_sha256']),frozen_new_files_verified=len(contract['files_sha256']),
        events=20,associated_documents=24,readable_pdfs=24,unreadable_documents=0,all_associated_documents_reviewed=True,
        full_pages_reextracted_and_rerendered=pages,sheets_reassembled=len(sheets),batch_ratio_fields_verified=26,batch_clock_fields_verified=26,new_issuer_complete_events=0,
        cumulative_reviewed_events=118,cumulative_issuer_complete_events=8,cumulative_partial_events=110,cumulative_unreviewed_events=98,cumulative_ratio_fields_verified=170,
        full_event_terms_remaining=208,registered178_remaining=98,full178_review_complete=False,new_settlement_passes=0,
        new_pnl_computed=False,real_settlement_error_cny=None,qualified_win_rate=None,network_requests=0,coverage_unchanged=True,model_unchanged=True,
        audit_source_sha256=sha(Path(__file__)),result_contract_sha256=sha(ROOT/'research/asr_v30_batch04_result_contract.json'))


if __name__=='__main__':
    if (PUB/'evidence_audit.json').exists():raise ValueError('Do not overwrite an audit receipt')
    try:result=audit()
    except Exception:
        with (PUB/('audit_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(),audit_source_sha256=sha(Path(__file__))),f,ensure_ascii=False,indent=2);f.write('\n')
        raise
    with (PUB/'evidence_audit.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(result)
