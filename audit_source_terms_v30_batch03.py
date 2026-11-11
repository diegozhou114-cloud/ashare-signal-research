"""Reconstruct frozen batch03 from PDF bytes, including an unreadable source.

Separate code path by the same agent; no recorder, production validator or
publisher is imported. This is not an external review or settlement audit.
"""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import time
import traceback

import pymupdf
from pypdf import PdfReader
from audit_source_terms_v30_batch01 import ROOT, RATIOS, CLOCKS, sha, load, norm, quote_text, source_clocks, Image

PUB = ROOT/'reports_v3/asr_v30/batch03'
FREEZE = '4858df3220f5f05f3c7a833ee20285181d01f219'
BANDS = ['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']
ZERO_PATTERN = r'公司本次仅进行现金红利分配,(?:无送股和转增分配|不送股,不转增股本)'


def joined(doc):
    return norm(''.join(re.sub(r'^\s*\d+\s*\n','',p['text']) for p in doc['pages']))


def cash_units(text):
    return [(int(u or 1),a) for u,a in re.findall(r'每(10|1)?股派(?:发)?现金(?:股利|红利)(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币)?\((?:含税|税前)\)',text)]


def source_values(doc,original):
    text = joined(doc)
    cash = {D(a)/u for u,a in cash_units(text)}
    cash.update(D(a) for a in re.findall(r'A股(?:末期)?每股现金红利人民币(\d+(?:\.\d+)?)元\((?:含税|税前)\)',text))
    assert len(cash) == 1,('ambiguous implementation cash',original['index'],cash)
    bonus = {D(a)/int(u or 1) for u,a in re.findall(r'每(10|1)?股(?:送|派送)红股(\d+(?:\.\d+)?)股',text)}
    capital = {D(a)/int(u or 1) for u,a in re.findall(r'每(10|1)?股转增(\d+(?:\.\d+)?)股',text)}
    zero = bool(re.search(ZERO_PATTERN,text))
    if zero: bonus.add(D(0));capital.add(D(0))
    assert len(bonus) <= 1 and len(capital) <= 1
    ratios = dict(zip(RATIOS,[next(iter(cash)),next(iter(bonus),None),next(iter(capital),None)]))
    return ratios|source_clocks(doc,original),zero


def personal_tax_block(text):
    # Start at the tax heading, then stop at the next investor category. Holding
    # period item (2) in Yonghui is inside the same personal block.
    headers = ['扣税说明','股息红利所得税扣缴']
    for h in headers:
        if h in text: text = text.partition(h)[2];break
    else:
        marker = '3、对于持有无限售条件流通股的个人股东'
        assert marker in text;text = text.partition(marker)[2];text = marker+text
    stop = re.search(r'(?:\(2\)|2[.、]|4、)(?=(?:对于|对持有|持有公司|根据))|对于持有本公司无限售条件A股股份的合格境外|对持有限售条件',text)
    block = text[:stop.start()] if stop else text
    assert '自然人股东' in block or '个人股东' in block
    return block


def source_tax(text):
    block = personal_tax_block(text)
    no_withholding = any(s in block for s in ['暂不扣缴所得税','暂不扣缴个人所得税','暂不扣缴其个人所得税','暂不代为扣缴个人所得税','暂不代扣代缴个人所得税'])
    if not no_withholding: assert any(s in block for s in ['先按5%','暂按5%','暂由公司统一按5%'])
    effective = set(re.findall(r'实际(?:税负|税率)(?:为)?(\d+)%',block))
    direct = {'20','10'} <= effective
    if not direct:
        assert '全额计入应纳税所得额' in block and '暂减按50%计入应纳税所得额' in block
        assert '上述所得统一适用20%的税率计征' in block
    exempt = '免征收个人所得税' in block or '暂免征收所得税' in block
    if not exempt: assert '5' in effective
    assert re.search(r'1个月(?:以内|内)',block) and '1个月以上至1年' in block
    first = block.partition('具体实际税负')[0]
    cash = re.findall(r'(?:每股(?:实际)?(?:派发|发放)现金(?:红利|股息)(?:为)?(?:税前)?(?:人民币)?|现金(?:红利|股息)(?:为)?每股(?:人民币)?|每股现金红利(?:人民币)?|现金红利按照每股)(\d+(?:\.\d+)?)元',first)
    assert len(set(cash)) <= 1,('initial cash ambiguity',cash)
    finals = re.findall(r'每股实际派发现金红利(\d+(?:\.\d+)?)元',block.partition('具体实际税负')[2])
    return dict(block=block,initial='0' if no_withholding else '0.05',
                basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES' if direct else 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE',
                rates=dict(zip(BANDS,['0.2','0.1','0' if exempt else '0.05'])),net=cash[0] if cash else None,finals=finals)


def verify_semantics(e,original):
    assert all(e[k] == original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    docs = {d['announcement_id']:d for d in original['documents']};ident = e['implementation_source_id']
    assert ident == original['source_id'] and docs[ident]['source_role'] == 'IMPLEMENTATION' and docs[ident]['source_available']
    expected,zero = source_values(docs[ident],original)
    unavailable = [d['announcement_id'] for d in original['documents'] if not d['source_available']]
    assert original['all_associated_documents_readable'] is (not unavailable)
    assert e['unavailable_source_ids'] == unavailable and e['all_associated_documents_reviewed'] is (not unavailable)
    assert e['visual_review_scope'] == 'AVAILABLE_PDF_PAGES_ONLY'
    for name,value in expected.items():
        f = e['fields'][name]
        assert (D(f['value']) == value if name in RATIOS and value is not None else f['value'] == value),(e['index'],name,value)
        if f['status'] == 'UNKNOWN':
            assert value is None and not f['evidence'] and f['reason'];continue
        assert f['evidence'] and all(q['announcement_id'] == ident for q in f['evidence'])
        clause = quote_text(f['evidence'],docs)
        if f['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
            assert name in CLOCKS[1:] and value is None and zero and re.fullmatch(ZERO_PATTERN,clause);continue
        assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
        if name in RATIOS:
            if value == 0:
                assert name in RATIOS[1:] and zero and re.fullmatch(ZERO_PATTERN,clause)
                assert (f['method'],f['unit_shares'],f['literal_amount']) == ('EXPLICIT_NEGATIVE',1,'0')
            else:
                assert name == RATIOS[0]
                values = cash_units(clause)
                if values: assert f['method'] == 'EXPLICIT_PER_UNIT'
                else:
                    values = [(1,a) for a in re.findall(r'A股每股现金红利人民币(\d+(?:\.\d+)?)元\(含税\)',clause)]
                    assert f['method'] == 'EXPLICIT_A_SHARE_CNY_PRETAX_HEADING'
                assert values == [(f['unit_shares'],f['literal_amount'])] and D(f['literal_amount'])/f['unit_shares'] == value
        else:
            assert name == CLOCKS[0] and f['method'] == 'EXPLICIT_SOURCE_CLAUSE' and '现金红利发放日' in clause
            # The quote itself must carry the correct date, not merely the full PDF.
            dummy = dict(pages=[dict(text=''.join(q['quote'] for q in f['evidence']))])
            assert source_clocks(dummy,original)[name] == value
    t = e['tax_terms'];facts = source_tax(joined(docs[ident]))
    assert all(q['announcement_id'] == ident for q in t['evidence']) and t['evidence']
    assert personal_tax_block(quote_text(t['evidence'],docs)) == facts['block']
    assert t['investor_scope'] == 'Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    assert t['initial_withholding_rate'] == facts['initial']
    assert t['initial_withholding_basis'] == 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    assert t['final_rates_basis'] == facts['basis'] and t['final_rates'] == facts['rates']
    assert t['initial_net_cash_per_share_announced'] == facts['net'] and t['initial_net_cash_evidence'] == []
    final = t['final_net_cash_per_share_announced']
    if facts['finals']:
        assert len(facts['finals']) == 3 and final == dict(zip(BANDS,facts['finals']))
        assert all(D(v) == expected[RATIOS[0]]*(1-D(facts['rates'][k])) for k,v in final.items())
    else: assert final is None
    assert t['supplement_per_share_announced'] is t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None
    assert t['capital_transfer_tax_status'] == 'UNKNOWN' and t['capital_transfer_tax_evidence'] == [] and t['account_tax_deduction_verified'] is False
    role = {68:'HKD_DECLARED_INTERIM_OR_ANNUAL_NOT_CURRENT_A_CNY',71:'EARLIER_PLAN_OR_CONVERTIBLE_STATUS_NOT_STOCK_STATUS',
            74:'DILUTED_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND',81:'EARLIER_PLAN_OR_CONVERTIBLE_STATUS_NOT_STOCK_STATUS',
            83:'DILUTED_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND',85:'DILUTED_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND'}.get(e['index'])
    assert [r['role'] for r in e['excluded_roles']] == ([role] if role else [])
    for r in e['excluded_roles']:
        clause = quote_text(r['evidence'],docs);assert all(v in clause for v in r['value'].split('/'))
        if role.startswith('HKD'):
            assert '港元' in clause and r['value'] == '2.49/2.60/5.09'
            assert any(docs[q['announcement_id']]['source_role'] == 'SUPPLEMENTARY' and '2.60' in norm(q['quote']) for q in r['evidence'])
        elif role.startswith('EARLIER'):
            assert all(docs[q['announcement_id']]['source_role'] == 'SUPPLEMENTARY' for q in r['evidence'])
            assert '转股' in clause and '停止' in clause
            assert r['value'] == ('3.587/113050' if e['index'] == 71 else '1.61/191011')
        else:
            assert all(q['announcement_id'] == ident for q in r['evidence']) and '总股本' in clause
            assert r['value'] in re.findall(r'≈(\d+(?:\.\d+)?)(?:\()?元',clause)
    assert bool(e['source_conflicts']) == (e['index'] == 80)
    for c in e['source_conflicts']:
        clause = quote_text(c['evidence'],docs)
        assert c['kind'] == 'MEETING_DISCLOSURE_YEAR_INCONSISTENCY_NOT_CORRECTED'
        assert c['announced_meeting'] == '2014-06-18' and c['announced_disclosure'] == '2013-06-19'
        assert '2014年6月18日' in clause and '2013年6月19日' in clause
    assert e['issuer_terms_complete'] is (zero and not unavailable) and e['primary_terms_reviewed'] is (zero and not unavailable)
    assert e['visual_reviewed'] is True and e['review_notes'] and e['allocation_rounding_evidence'] == []
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']: assert e[k] is False


def verify_progress(spec,review,actual,summary):
    expected = deepcopy(load('reports_v3/asr_v30/batch02/term_review_progress.json'));by_index = {e['index']:e for e in review['events']}
    for r in expected:
        if r['index'] not in by_index: continue
        e = by_index[r['index']];assert r['review_state'] == 'UNREVIEWED'
        r.update(review_state='ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS',
                 source_verified_ratios={k:e['fields'][k]['value'] for k in RATIOS},source_review='reports_v3/asr_v30/batch03/source_review.json')
    assert actual == expected and len(actual) == len({r['index'] for r in actual}) == 216
    source = load(spec['event_file'])
    assert [[r[k] for k in ['index','symbol','ex_date']] for r in actual] == [[r[k] for k in ['index','symbol','ex_date']] for r in source]
    assert all(r[k] is False for r in actual for k in ['settlement_pass','account_allocation_verified','books_posted'])
    assert dict(Counter(r['review_state'] for r in actual)) == summary['cumulative_review_states'] == {'PARTIAL_SOURCE_FIELDS':90,'ISSUER_TERMS_COMPLETE':8,'UNREVIEWED':118}
    assert summary['prior_progress'] == 'reports_v3/asr_v30/batch02/term_review_progress.json'
    assert summary['cumulative_reviewed_events'] == sum(r['review_state'] != 'UNREVIEWED' for r in actual) == 98
    assert summary['cumulative_source_verified_ratio_fields'] == sum(v is not None for r in actual for v in r['source_verified_ratios'].values()) == 144
    assert summary['full_event_terms_remaining'] == 208 and summary['registered178_reviewed'] == 60 and summary['registered178_remaining'] == 118
    assert summary['full178_review_complete'] is summary['full216_review_complete'] is False
    cases = load('reports_v3/asr_v25/cases.json');assert len(cases) == 770
    selected = [c for c in cases if c['event_index'] in by_index];complete = [c for c in selected if by_index[c['event_index']]['issuer_terms_complete']]
    assert summary['batch_associations'] == len(selected) == 70 and summary['batch_associations_by_model'] == dict(Counter(c['model'] for c in selected)) == {'asr':58,'ridge':12}
    assert summary['batch_issuer_complete_associations'] == len(complete) == 9 and summary['batch_issuer_complete_associations_by_model'] == {'asr':9}
    assert summary['total_scope_asr_associations'] == Counter(c['model'] for c in cases)['asr'] == 630
    assert summary['total_scope_events'] == 216 and summary['total_scope_associations'] == 770
    assert summary['full_coverage_observed_events'] == 662 and summary['full_coverage_associations'] == 2038
    assert summary['capital_cny'] == 200000 and summary['short_term_cap_fraction'] == 1.0
    assert summary['new_settlement_passes'] == summary['original_overdue_batches_closed'] == 0
    assert summary['qualified_win_rate'] is summary['real_settlement_error_cny'] is None
    assert all(summary[k] is False for k in ['new_pnl_computed','model_retrained','new_market_backtest','win_rate_improvement_proven'])
    assert summary['network_requests'] == 0 and summary['coverage_unchanged'] is True
    for p,digest in summary['output_sha256'].items(): assert sha(ROOT/p) == digest


def audit():
    spec = load('research/asr_v30_remaining_source_terms.json');contract = load('research/asr_v30_batch03_result_contract.json')
    groups = [(spec['frozen_sha256'],None),(contract['prior_release_files_sha256'],contract['previous_release_commit']),
              (contract['format_handling_files_sha256'],contract['format_handling_commit']),(contract['files_sha256'],FREEZE)]
    for files,commit in groups:
        for p,digest in files.items():
            assert sha(ROOT/p) == digest,p
            if commit: assert (ROOT/p).read_bytes() == subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)
    for commit,p in [('0b6d8e7','research/asr_v30_remaining_source_terms.json'),(FREEZE,'research/asr_v30_batch03_result_contract.json')]:
        assert (ROOT/p).read_bytes() == subprocess.check_output(['git','show',commit+':'+p],cwd=ROOT)
    pack = load('reports_v3/asr_v30/batch03/visual_pack.json');review = load('reports_v3/asr_v30/batch03/source_review.json')
    sheets = load('reports_v3/asr_v30/batch03/reading_sheets.json');summary = load('reports_v3/asr_v30/batch03/summary.json')
    assert [e['index'] for e in pack] == [e['index'] for e in review['events']] == spec['batches'][2]['event_indices']
    sources = {d['announcement_id']:d for d in load(spec['document_file'])};events = {e['index']:e for e in load(spec['event_file'])}
    pages = readable = failed = 0
    for original,event in zip(pack,review['events']):
        source = events[original['index']]
        assert all(original[k] == source[k] for k in ['index','symbol','record_date','ex_date','source_id'])
        assert [d['announcement_id'] for d in original['documents']] == source['document_ids'];flat = []
        for doc in original['documents']:
            d = sources[doc['announcement_id']]
            if not doc['source_available']:
                assert original['index'] == 80 and doc['announcement_id'] == '1200008448'
                assert doc == dict(d,source_available=False,review_status='FORMAT_FAILURE_UNREVIEWABLE',pages=[])
                assert d['status'] == 'FORMAT_FAILURE_RETAINED' and d['primary_terms_reviewed'] is False
                assert d['error'] == 'HTTP200 non-PDF' and 'source_file' not in d
                failed += 1;continue
            readable += 1
            assert all(doc[k] == d[k] for k in ['title','source_role','source_file','source_sha256'])
            assert sha(ROOT/doc['source_file']) == doc['source_sha256']
            texts = [p.extract_text() or '' for p in PdfReader(ROOT/doc['source_file']).pages]
            assert texts == load(d['text_file'])['pages'] == [p['text'] for p in doc['pages']]
            with pymupdf.open(ROOT/doc['source_file']) as pdf:
                assert len(pdf) == len(texts)
                for n,p in enumerate(doc['pages']):
                    assert p['page'] == n+1 and hashlib.sha256(texts[n].encode()).hexdigest() == p['text_sha256']
                    rendered = pdf[n].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).tobytes('png')
                    assert hashlib.sha256(rendered).hexdigest() == sha(ROOT/p['image_file']) == p['image_sha256']
                    flat.append({k:p[k] for k in ['page','image_file','image_sha256']}|dict(announcement_id=doc['announcement_id']));pages += 1
        selected = [s for s in sheets if s['index'] == original['index']]
        assert event['reading_sheets'] == selected and [p for s in selected for p in s['pages']] == flat
        verify_semantics(event,original)
    for s in sheets:
        images = [Image.open(ROOT/p['image_file']).convert('RGB') for p in s['pages']]
        w,h = max(im.width for im in images),max(im.height for im in images)
        canvas = Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
        for n,im in enumerate(images):canvas.paste(im,((n%2)*w,(n//2)*h))
        buf = io.BytesIO();canvas.save(buf,format='PNG')
        assert hashlib.sha256(buf.getvalue()).hexdigest() == sha(ROOT/s['image_file']) == s['image_sha256']
    assert len(pack) == summary['batch_events'] == 20
    assert readable == review['readable_pdfs_reviewed'] == 23 and failed == review['unreadable_documents'] == 1
    assert readable+failed == summary['batch_documents'] == review['associated_documents'] == 24
    assert review['all_associated_documents_reviewed'] is False
    assert pages == summary['batch_pages_visually_reviewed'] == 77 and len(sheets) == summary['batch_reading_sheets'] == 23
    assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in RATIOS) == summary['batch_ratio_fields_verified'] == 26
    assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in CLOCKS) == summary['batch_clock_fields_verified'] == 20
    assert sum(e['issuer_terms_complete'] for e in review['events']) == summary['batch_issuer_complete_events'] == 3
    assert review['visual_pack_sha256'] == sha(PUB/'visual_pack.json') and review['reading_sheets_sha256'] == sha(PUB/'reading_sheets.json')
    assert review['status'] == summary['status'] == 'PAPER_ONLY_BLOCKED' and review['network_requests'] == 0 and review['qualified_win_rate'] is None
    assert review['full178_review_complete'] is review['full216_review_complete'] is review['new_pnl_computed'] is False
    verify_progress(spec,review,load('reports_v3/asr_v30/batch03/term_review_progress.json'),summary)
    tests = load('reports_v3/asr_v30/batch03/test_results.json')
    assert tests['modules'] == load('reports_v3/asr_v30/batch02/test_results.json')['modules']+['test_source_terms_v30_batch03']
    assert tests['passed'] and tests['model_unchanged'] and tests['network_requests'] == 0 and tests['tests_run'] == summary['regression_tests'] == 660
    assert sha(ROOT/spec['coverage_file']) == summary['coverage_sha256'] == '90022fda12be6d59e058b717af1215ae1b58386b296b0c290dad99c69dd32c86'
    assert sha(ROOT/'models_v3/bundle.joblib') == summary['model_bundle_sha256'] == tests['model_hash_before'] == tests['model_hash_after']
    return dict(status='PASS_BATCH03_AVAILABLE_SOURCE_TERMS_NOT_SETTLEMENT',audited_at=datetime.now(timezone.utc).isoformat(),
        independent_code_path=True,external_reviewer=False,full216_progress_verified=True,
        source_registration_commit='0b6d8e7',format_handling_commit='3a01aa0',source_result_freeze_commit=FREEZE,previous_release_commit=contract['previous_release_commit'],
        frozen_old_files_verified=len(spec['frozen_sha256']),previous_release_files_verified=len(contract['prior_release_files_sha256']),frozen_new_files_verified=len(contract['files_sha256']),
        events=20,associated_documents=24,readable_pdfs=23,unreadable_documents=1,all_associated_documents_reviewed=False,
        full_pages_reextracted_and_rerendered=pages,sheets_reassembled=len(sheets),batch_ratio_fields_verified=26,batch_clock_fields_verified=20,new_issuer_complete_events=3,
        cumulative_reviewed_events=98,cumulative_issuer_complete_events=8,cumulative_partial_events=90,cumulative_unreviewed_events=118,cumulative_ratio_fields_verified=144,
        full_event_terms_remaining=208,registered178_remaining=118,full178_review_complete=False,new_settlement_passes=0,
        new_pnl_computed=False,real_settlement_error_cny=None,qualified_win_rate=None,network_requests=0,coverage_unchanged=True,model_unchanged=True,
        audit_source_sha256=sha(Path(__file__)),result_contract_sha256=sha(ROOT/'research/asr_v30_batch03_result_contract.json'))


if __name__ == '__main__':
    if (PUB/'evidence_audit.json').exists(): raise ValueError('Do not overwrite an audit receipt')
    try: result = audit()
    except Exception:
        with (PUB/('audit_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(),audit_source_sha256=sha(Path(__file__))),f,ensure_ascii=False,indent=2);f.write('\n')
        raise
    with (PUB/'evidence_audit.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(result)
