"""Re-extract frozen batch02 facts; no production validator or recorder imports.

This is a separate code path run by the same agent, not an external review.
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

import pymupdf
from pypdf import PdfReader
from audit_source_terms_v30_batch01 import ROOT, RATIOS, CLOCKS, sha, load, norm, quote_text, cash_matches, chinese_date, Image

PUB = ROOT/'reports_v3/asr_v30/batch02'
FREEZE = 'a9ac2b9'
BANDS = ['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def source_values(doc, original):
    text = norm(''.join(p['text'] for p in doc['pages']))
    cash = {D(a)/u for u,a in cash_matches(text)}
    cash.update(D(a) for a in re.findall(r'A股每股现金红利\(税前\)(\d+(?:\.\d+)?)元',text))
    assert len(cash) == 1, ('ambiguous cash',original['index'],cash)
    bonus = {D(a)/int(u or 1) for u,a in re.findall(r'每(10|1)?股送红股(\d+(?:\.\d+)?)股',text)}
    transfer = {D(a)/int(u or 1) for u,a in re.findall(r'每(10|1)?股转增(\d+(?:\.\d+)?)股',text)}
    # Xinhua's heading supplies an independently stated unit for its compound sentence.
    transfer.update(D(a)/10 for a in re.findall(r'每10股转增股数(\d+(?:\.\d+)?)每股转增股数',text))
    no_shares = bool(re.search(r'(?:公司不派送红股或转增股本|仅进行现金红利分配,无送股和转增股份|仅进行现金红利分配,不涉及送转股或转增)',text))
    if no_shares: bonus.add(D(0)); transfer.add(D(0))
    assert len(bonus) <= 1 and len(transfer) <= 1
    raw = '\n'.join(p['text'] for p in doc['pages'])
    # Normalize full-width A and punctuation while retaining table-cell whitespace.
    import unicodedata
    raw = unicodedata.normalize('NFKC',raw)
    day = r'(\d{4}/\d{1,2}/\d{1,2})'
    table = re.findall(r'现金红利发放日\s*A股\s*'+day+r'\s*[-－]\s*'+day+r'\s+'+day,raw)
    parse = lambda s:date(*map(int,s.split('/'))).isoformat()
    paid = set()
    for record,ex,pay in table:
        assert [parse(record),parse(ex)] == [original['record_date'],original['ex_date']]
        paid.add(parse(pay))
    # A leading B-share label must not be discarded to obtain a second cash date.
    for m in re.finditer(r'(A股|B股)?现金红利发放日[:：]?(\d{4}年\d+月\d+日)',text):
        if m[1] != 'B股': paid.add(chinese_date(m[2]))
    assert len(paid) == 1, ('cash date',original['index'],paid)
    listed = {chinese_date(v) for v in re.findall(r'新增(?:无限售条件流通股份上市(?:流通)?日|股份可上市流通日)[:：]?(\d{4}年\d+月\d+日)',text)}
    credited = {chinese_date(v) for v in re.findall(r'公司所分派股份于(\d{4}年\d+月\d+日)上海证券交易所收市后直接计入公司股东账户',text)}
    assert len(listed) <= 1 and len(credited) <= 1
    return dict(zip(RATIOS+CLOCKS,[next(iter(cash)),next(iter(bonus),None),next(iter(transfer),None),next(iter(paid)),next(iter(credited),None),next(iter(listed),None)])),no_shares


def tax_source(text):
    if 'A股股东的现金红利发放' in text: text = text.split('A股股东的现金红利发放',1)[1]
    # Use numbered tax paragraphs, independently of production's investor-word matcher.
    m = re.search(r'(?:\(1\)|1\)|[34]、)(?=[^。]{0,180}(?:自然人|个人股东))',text)
    assert m, 'No numbered personal tax paragraph'
    personal = text[m.end():]
    stop = re.search(r'(?:\([2-9]\)|[4-9]、)(?:对|持有|属于|境外)|合格境外机构投资者|B股股东的现金红利发放',personal)
    if stop: personal = personal[:stop.start()]
    assert '自然人' in personal or '个人股东' in personal
    temporary = re.search(r'暂不(?:扣缴|代扣代缴)(?:个人)?所得税',personal)
    initial = D(0) if temporary else D('.05')
    if not temporary: assert re.search(r'(?:先按(?:照)?|暂按)5%',personal)
    effective = set(re.findall(r'实际(?:税负(?:比率)?|税率|计征税率)为(?:股息红利所得的)?(\d+)%',personal))
    table = '公司本次每股股息红利对应税款' in personal
    if table:
        assert '全额计入20%0.1元' in personal and '50%计入10%0.05元' in personal
        basis = 'EXPLICIT_ANNOUNCED_TAX_TABLE'
    elif {'20','10'} <= effective:
        basis = 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'
    elif '上述所得统一适用20%的税率计征个人所得税' in personal:
        assert '全额计入应纳税所得额' in personal and '暂减按50%计入应纳税所得额' in personal
        basis = 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE'
    else:
        assert not effective and '财税' in personal
        basis = 'UNKNOWN'
    exempt = '暂免征' in personal
    rates = None if basis == 'UNKNOWN' else dict(zip(BANDS,['0.2','0.1','0' if exempt else '0.05']))
    if rates and not exempt: assert '5' in effective
    initial_text = personal.split('具体实际税负',1)[0]
    amounts = re.findall(r'(?:每股(?:实际)?(?:派发|发放)现金红利(?:为)?(?:人民币)?|(?:实际)?派发现金红利为每股(?:人民币)?)(\d+(?:\.\d+)?)元',initial_text)
    headline = re.findall(r'每股派发现金红利\(扣税后\):个人股东和证券投资基金股东红利为人民币(\d+(?:\.\d+)?)元',text)
    assert len(set(amounts)) <= 1 and len(headline) <= 1
    net = (headline or amounts or [None])[0]
    finals = re.findall(r'(?:扣税后实际发放现金红利为每股|实际发放现金红利为每股)(\d+(?:\.\d+)?)元',personal)
    supplements = re.findall(r'每股补缴税款(\d+(?:\.\d+)?)元',personal)
    if supplements: assert '先进先出' in personal and set(supplements) == {'0.05','0.1'} and exempt
    return dict(personal=personal,initial=initial,basis=basis,rates=rates,net=net,headline=headline,finals=finals,supplements=supplements)


def verify_semantics(e, original):
    assert all(e[k] == original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    documents = {d['announcement_id']:d for d in original['documents']}
    ident = e['implementation_source_id']; assert ident == original['source_id']
    doc = documents[ident]; assert doc['source_role'] == 'IMPLEMENTATION'
    text = norm(''.join(p['text'] for p in doc['pages']))
    expected,no_shares = source_values(doc,original)
    for name,value in expected.items():
        f = e['fields'][name]
        assert (D(f['value']) == value if name in RATIOS and value is not None else f['value'] == value), (e['index'],name,value)
        if f['status'] == 'UNKNOWN':
            assert value is None and f['evidence'] == [] and f['reason']; continue
        assert f['evidence'] and all(q['announcement_id'] == ident for q in f['evidence'])
        clause = quote_text(f['evidence'],documents)
        if f['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
            assert name in CLOCKS[1:] and no_shares and value is None
            assert re.search(r'(?:不派送红股或转增股本|无送股和转增股份|不涉及送转股或转增)',clause); continue
        assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and value is not None
        assert f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
        if name in RATIOS:
            if value == 0:
                assert no_shares and f['method'] == 'EXPLICIT_NEGATIVE' and f['literal_amount'] == '0' and f['unit_shares'] == 1
                assert re.search(r'(?:不派送红股或转增股本|无送股和转增股份|不涉及送转股或转增)',clause)
            else:
                if name == RATIOS[0]:
                    values = cash_matches(clause)
                    if values: assert f['method'] == 'EXPLICIT_PER_UNIT'
                    else:
                        values = [(1,v) for v in re.findall(r'A股每股现金红利\(税前\)(\d+(?:\.\d+)?)元',clause)]
                        assert f['method'] == 'EXPLICIT_A_SHARE_PRETAX_HEADING'
                elif f['method'] == 'EXPLICIT_SHARED_PER_TEN_UNIT':
                    assert name == 'transfer_per_share' and '每10股派发现金红利' in clause
                    values = [(10,v) for v in re.findall(r'\(含税\),转增(\d+(?:\.\d+)?)股',clause)]
                else:
                    label = '送红股' if name == RATIOS[1] else '转增'
                    values = [(int(u or 1),v) for u,v in re.findall(r'每(10|1)?股'+label+r'(\d+(?:\.\d+)?)股',clause)]
                    assert f['method'] == 'EXPLICIT_PER_UNIT'
                    if name == 'transfer_per_share': assert '资本公积金' in clause
                assert values == [(f['unit_shares'],f['literal_amount'])] and D(f['literal_amount'])/f['unit_shares'] == value
        else:
            assert f['method'] == 'EXPLICIT_SOURCE_CLAUSE'
            if name == CLOCKS[0]: assert '现金红利发放日' in clause
            elif name == CLOCKS[1]: assert '收市后直接计入公司股东账户' in clause
            else: assert '上市' in clause
    t = e['tax_terms']; facts = tax_source(text)
    quoted = quote_text(t['evidence'],documents)
    # The separate headline is quoted in its own field; everything else comes from the tax paragraph.
    quoted_facts = tax_source(quoted)
    assert all(quoted_facts[k] == facts[k] for k in ['initial','basis','rates','finals','supplements'])
    assert t['investor_scope'] == 'Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    assert t['initial_withholding_basis'] == 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    assert D(t['initial_withholding_rate']) == facts['initial']
    assert t['final_rates'] == facts['rates'] and t['final_rates_basis'] == facts['basis']
    assert t['initial_net_cash_per_share_announced'] == facts['net']
    if facts['headline']:
        assert facts['net'] in quote_text(t['initial_net_cash_evidence'],documents)
        assert '个人股东和证券投资基金' in quote_text(t['initial_net_cash_evidence'],documents)
    else:
        assert t['initial_net_cash_evidence'] == [] and quoted_facts['net'] == facts['net']
    if facts['finals']:
        final = {k:expected[RATIOS[0]]*(1-D(v)) for k,v in facts['rates'].items()}
        assert set(final.values()) == {D(v) for v in facts['finals']}
        assert {k:D(v) for k,v in t['final_net_cash_per_share_announced'].items()} == final
    else: assert t['final_net_cash_per_share_announced'] is None
    if facts['supplements']:
        assert t['supplement_per_share_announced'] == dict(zip(BANDS,['0.1','0.05','0']))
        assert all(expected[RATIOS[0]]*D(facts['rates'][k]) == D(v) for k,v in t['supplement_per_share_announced'].items())
    else: assert t['supplement_per_share_announced'] is None
    assert t['bonus_tax_basis_per_share'] is t['supplement_per_share_derived'] is None
    assert t['capital_transfer_tax_status'] == 'UNKNOWN' and t['capital_transfer_tax_evidence'] == []
    assert t['account_tax_deduction_verified'] is False
    roles = []
    if re.search(r'B股每股现金红利(?:\(税前\))?\d+\.\d+美元',text): roles.append('B_SHARE_USD_CASH_NOT_A_SHARE_CNY')
    if '虚拟分派的' in text: roles.append('VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND')
    if '公司本次每股股息红利对应税款' in text: roles.append('TAX_LIABILITY_NOT_CASH_DIVIDEND')
    assert [r['role'] for r in e['excluded_roles']] == roles
    for r in e['excluded_roles']:
        clause = quote_text(r['evidence'],documents); assert all(v in clause for v in r['value'].split('/'))
        if r['role'].startswith('B_SHARE'): assert 'B股' in clause and '美元' in clause
        if r['role'].startswith('VIRTUAL'): assert '虚拟分派' in clause
        if r['role'].startswith('TAX_LIABILITY'): assert '对应税款' in clause
    anomaly = expected[CLOCKS[1]] is not None and expected[CLOCKS[1]] < original['ex_date']
    assert bool(e['source_conflicts']) == anomaly
    for c in e['source_conflicts']:
        assert c['kind'] == 'ANNOUNCED_CREDIT_PRECEDES_EX_DATE_NOT_CORRECTED'
        assert c['announced_credit'] == expected[CLOCKS[1]] and c['account_credit_verified'] is False
        assert c['evidence'] == e['fields'][CLOCKS[1]]['evidence']
    assert e['issuer_terms_complete'] is no_shares and e['primary_terms_reviewed'] is no_shares
    assert e['visual_reviewed'] is True and e['review_notes'] and e['allocation_rounding_evidence'] == []
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
        assert e[k] is False


def verify_progress(spec, review, actual, summary):
    prior = load('reports_v3/asr_v30/batch01/term_review_progress.json'); expected = deepcopy(prior)
    by_index = {e['index']:e for e in review['events']}
    for r in expected:
        if r['index'] not in by_index: continue
        e = by_index[r['index']]; assert r['review_state'] == 'UNREVIEWED'
        r.update(review_state='ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS',
                 source_verified_ratios={k:e['fields'][k]['value'] for k in RATIOS},source_review='reports_v3/asr_v30/batch02/source_review.json')
    assert actual == expected and len(actual) == len({r['index'] for r in actual}) == 216
    source = load(spec['event_file'])
    assert [[r[k] for k in ['index','symbol','ex_date']] for r in actual] == [[r[k] for k in ['index','symbol','ex_date']] for r in source]
    assert all(r[k] is False for r in actual for k in ['settlement_pass','account_allocation_verified','books_posted'])
    states = dict(Counter(r['review_state'] for r in actual))
    assert states == summary['cumulative_review_states'] == {'PARTIAL_SOURCE_FIELDS':73,'ISSUER_TERMS_COMPLETE':5,'UNREVIEWED':138}
    assert summary['prior_progress'] == 'reports_v3/asr_v30/batch01/term_review_progress.json'
    assert summary['cumulative_reviewed_events'] == sum(r['review_state'] != 'UNREVIEWED' for r in actual) == 78
    assert summary['cumulative_source_verified_ratio_fields'] == sum(v is not None for r in actual for v in r['source_verified_ratios'].values()) == 118
    assert summary['full_event_terms_remaining'] == 216-states['ISSUER_TERMS_COMPLETE'] == 211
    assert summary['registered178_reviewed'] == 40 and summary['registered178_remaining'] == 138
    assert summary['full178_review_complete'] is summary['full216_review_complete'] is False
    cases = load('reports_v3/asr_v25/cases.json'); assert len(cases) == 770
    selected = [c for c in cases if c['event_index'] in by_index]
    complete = [c for c in selected if by_index[c['event_index']]['issuer_terms_complete']]
    assert summary['batch_associations'] == len(selected) == 71 and summary['batch_associations_by_model'] == dict(Counter(c['model'] for c in selected))
    assert summary['batch_issuer_complete_associations'] == len(complete) == 12
    assert summary['batch_issuer_complete_associations_by_model'] == dict(Counter(c['model'] for c in complete))
    assert summary['total_scope_asr_associations'] == Counter(c['model'] for c in cases)['asr'] == 630
    assert summary['new_settlement_passes'] == summary['original_overdue_batches_closed'] == 0
    assert summary['qualified_win_rate'] is summary['real_settlement_error_cny'] is None
    assert all(summary[k] is False for k in ['new_pnl_computed','model_retrained','new_market_backtest','win_rate_improvement_proven'])
    for file,digest in summary['output_sha256'].items(): assert sha(ROOT/file) == digest


def audit():
    spec = load('research/asr_v30_remaining_source_terms.json'); contract = load('research/asr_v30_batch02_result_contract.json')
    for commit,file in [('0b6d8e7','research/asr_v30_remaining_source_terms.json'),(FREEZE,'research/asr_v30_batch02_result_contract.json')]:
        assert (ROOT/file).read_bytes() == subprocess.check_output(['git','show',commit+':'+file],cwd=ROOT)
    for group in [spec['frozen_sha256'],contract['prior_release_files_sha256'],contract['files_sha256']]:
        for file,digest in group.items(): assert sha(ROOT/file) == digest,file
    for group,commit in [(contract['prior_release_files_sha256'],contract['previous_release_commit']),(contract['files_sha256'],FREEZE)]:
        for file in group: assert (ROOT/file).read_bytes() == subprocess.check_output(['git','show',commit+':'+file],cwd=ROOT)
    pack = load('reports_v3/asr_v30/batch02/visual_pack.json'); review = load('reports_v3/asr_v30/batch02/source_review.json')
    sheets = load('reports_v3/asr_v30/batch02/reading_sheets.json'); summary = load('reports_v3/asr_v30/batch02/summary.json')
    assert [e['index'] for e in pack] == [e['index'] for e in review['events']] == spec['batches'][1]['event_indices']
    source_events = {e['index']:e for e in load(spec['event_file'])}; source_docs = {d['announcement_id']:d for d in load(spec['document_file'])}
    pages = 0
    for original,event in zip(pack,review['events']):
        source = source_events[original['index']]
        assert all(source[k] == original[k] for k in ['index','symbol','record_date','ex_date','source_id'])
        assert [d['announcement_id'] for d in original['documents']] == source['document_ids']
        flat = []
        for doc in original['documents']:
            d = source_docs[doc['announcement_id']]
            assert all(doc[k] == d[k] for k in ['title','source_role','source_file','source_sha256'])
            assert sha(ROOT/doc['source_file']) == doc['source_sha256']
            texts = [p.extract_text() or '' for p in PdfReader(ROOT/doc['source_file']).pages]
            assert texts == load(d['text_file'])['pages'] == [p['text'] for p in doc['pages']]
            with pymupdf.open(ROOT/doc['source_file']) as pdf:
                assert len(pdf) == len(doc['pages'])
                for n,p in enumerate(doc['pages']):
                    assert p['page'] == n+1 and hashlib.sha256(texts[n].encode()).hexdigest() == p['text_sha256']
                    rendered = pdf[n].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).tobytes('png')
                    assert hashlib.sha256(rendered).hexdigest() == sha(ROOT/p['image_file']) == p['image_sha256']
                    flat.append({k:p[k] for k in ['page','image_file','image_sha256']}|dict(announcement_id=doc['announcement_id'])); pages += 1
        selected = [s for s in sheets if s['index'] == original['index']]
        assert event['reading_sheets'] == selected and [p for s in selected for p in s['pages']] == flat
        verify_semantics(event,original)
    for s in sheets:
        images = [Image.open(ROOT/p['image_file']).convert('RGB') for p in s['pages']]
        w,h = max(im.width for im in images),max(im.height for im in images)
        canvas = Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
        for n,im in enumerate(images): canvas.paste(im,((n%2)*w,(n//2)*h))
        buf = io.BytesIO(); canvas.save(buf,format='PNG')
        assert hashlib.sha256(buf.getvalue()).hexdigest() == sha(ROOT/s['image_file']) == s['image_sha256']
    assert len(pack) == summary['batch_events'] == summary['batch_documents'] == 20
    assert pages == summary['batch_pages_visually_reviewed'] == 69 and len(sheets) == summary['batch_reading_sheets'] == 22
    assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in RATIOS) == summary['batch_ratio_fields_verified'] == 30
    assert sum(e['fields'][k]['value'] is not None for e in review['events'] for k in CLOCKS) == summary['batch_clock_fields_verified'] == 24
    assert sum(e['issuer_terms_complete'] for e in review['events']) == summary['batch_issuer_complete_events'] == 3
    assert review['visual_pack_sha256'] == sha(PUB/'visual_pack.json') and review['reading_sheets_sha256'] == sha(PUB/'reading_sheets.json')
    assert review['status'] == summary['status'] == 'PAPER_ONLY_BLOCKED' and review['network_requests'] == 0 and review['qualified_win_rate'] is None
    assert review['full178_review_complete'] is review['full216_review_complete'] is review['new_pnl_computed'] is False
    verify_progress(spec,review,load('reports_v3/asr_v30/batch02/term_review_progress.json'),summary)
    tests = load('reports_v3/asr_v30/batch02/test_results.json')
    assert tests['modules'] == load('reports_v3/asr_v30/batch01/test_results.json')['modules']+['test_source_terms_v30_batch02']
    assert tests['passed'] and tests['model_unchanged'] and tests['network_requests'] == 0 and tests['tests_run'] == summary['regression_tests'] == 630
    assert sha(ROOT/spec['coverage_file']) == summary['coverage_sha256'] == '90022fda12be6d59e058b717af1215ae1b58386b296b0c290dad99c69dd32c86'
    assert sha(ROOT/'models_v3/bundle.joblib') == summary['model_bundle_sha256'] == tests['model_hash_before'] == tests['model_hash_after']
    return dict(status='PASS_BATCH02_SOURCE_TERMS_NOT_SETTLEMENT',audited_at=datetime.now(timezone.utc).isoformat(),
        independent_code_path=True,external_reviewer=False,full216_progress_verified=True,
        source_registration_commit='0b6d8e7',source_result_freeze_commit=FREEZE,previous_release_commit=contract['previous_release_commit'],
        frozen_old_files_verified=len(spec['frozen_sha256']),previous_release_files_verified=len(contract['prior_release_files_sha256']),frozen_new_files_verified=len(contract['files_sha256']),
        events=20,documents=20,full_pages_reextracted_and_rerendered=pages,sheets_reassembled=len(sheets),
        batch_ratio_fields_verified=30,batch_clock_fields_verified=24,new_issuer_complete_events=3,
        cumulative_reviewed_events=78,cumulative_issuer_complete_events=5,cumulative_partial_events=73,cumulative_unreviewed_events=138,cumulative_ratio_fields_verified=118,
        full_event_terms_remaining=211,registered178_remaining=138,full178_review_complete=False,new_settlement_passes=0,
        new_pnl_computed=False,real_settlement_error_cny=None,qualified_win_rate=None,network_requests=0,coverage_unchanged=True,model_unchanged=True,
        audit_source_sha256=sha(Path(__file__)),result_contract_sha256=sha(ROOT/'research/asr_v30_batch02_result_contract.json'))


if __name__ == '__main__':
    if (PUB/'evidence_audit.json').exists(): raise ValueError('Do not overwrite an audit receipt')
    try:
        result = audit()
    except Exception:
        with (PUB/('audit_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(),audit_source_sha256=sha(Path(__file__))),f,ensure_ascii=False,indent=2);f.write('\n')
        raise
    with (PUB/'evidence_audit.json').open('x') as f: json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print(result)
