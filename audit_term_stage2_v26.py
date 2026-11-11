"""Independently re-extract frozen PDFs and check the twenty-event review semantics."""
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile

import pymupdf
from pypdf import PdfReader
sys.path.append('/Users/diegozhou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages')
from PIL import Image

from audit_term_review_v26 import ROOT, RATIOS, CLOCKS, sha, load, norm, registered, span, source_quote, dates, verify_clock

PUB = ROOT/'reports_v3/asr_v26/stage2'
D = Decimal


def ratio_stage2(name, f, documents, implementation):
    if f['status'] == 'UNKNOWN':
        assert f['value'] is None and f['evidence'] == [] and f['reason']
        return
    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY'
    assert f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
    assert f['evidence'] and all(q['announcement_id'] == implementation for q in f['evidence'])
    text = source_quote(f, documents)
    if f['method'] == 'EXPLICIT_NEGATIVE':
        assert name == 'transfer_per_share' and text == '本次不实施公积金转增股本方案'
        assert (f['value'], f['unit_shares'], f['literal_amount']) == ('0', 1, '0')
        return
    assert f['method'] in ['EXPLICIT_PER_UNIT', 'CROSS_PAGE_EXPLICIT_PER_UNIT']
    if name == 'gross_cash_per_share':
        assert '含税' in text and not any(s in text for s in ['扣税后', '税后', '美元', '港币', '港元'])
        pattern = r'每(10|1)?股派(?:发|送)?现金(?:红利|股息)?(?:人民币)?(\d+(?:\.\d+)?)元'
    elif name == 'bonus_per_share':
        pattern = r'每(10|1)?股(?:派送|送)红股(\d+(?:\.\d+)?)股'
    else:
        assert name == 'transfer_per_share' and '资本公积' in text
        pattern = r'每(10|1)?股(?:资本公积)?转增(\d+(?:\.\d+)?)股'
    m = re.search(pattern, text)
    assert m, ('unrecognized source ratio', name, text)
    unit, literal = int(m[1] or 1), m[2]
    assert (f['unit_shares'], f['literal_amount']) == (unit, literal)
    assert D(f['value']) == D(literal)/unit > 0


def clock_stage2(name, f, e, documents):
    if f['status'] == 'UNKNOWN':
        assert f['value'] is None and f['evidence'] == []
        return
    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY'
    assert f['method'] == 'EXPLICIT_SOURCE_CLAUSE'
    assert f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
    assert f['evidence'] and all(q['announcement_id'] == e['implementation_source_id'] for q in f['evidence'])
    text = ''.join(span(q, documents) for q in f['evidence'])
    if '股份类别股权登记日' in text:
        verify_clock(name, f, e, documents)
        return
    assert name != 'share_credit_date_announced', 'Listing or generic direct credit is not a dated credit clause'
    if name == 'cash_pay_date_announced':
        assert re.match(r'现金红利发放日[:：]?\d{4}年', text)
    else:
        assert name == 'first_trading_date_announced'
        assert re.match(r'新增(?:无限售条件流通|可流通)股份上市日[:：]?\d{4}年', text)
    values = dates(text)
    assert len(values) == 1 and f['value'] == values[0]


def natural_tax_text(tax, documents, implementation):
    assert tax['evidence'] and all(q['announcement_id'] == implementation for q in tax['evidence'])
    text = ''.join(span(q, documents) for q in tax['evidence'])
    # Locate the natural-person subsection, excluding headlines with other investor net amounts.
    start = re.search(r'(?:\([12]\)|1、)(?:对于)?[^()。]{0,60}(?:个人股东|自然人股东|自然人A股东|自然人股)', text)
    if not start:
        start = re.search(r'对于持有本公司股票的个人股东', text)
    assert start, 'No applicable natural-person subsection'
    text = text[start.start():]
    ends = [m.start() for m in re.finditer(r'\([2345]\)(?:对于|对持有|持有|通过)|[2345]、对于|对于持有本公司股票的合格境外机构投资者', text) if m.start() > 0]
    return text[:min(ends)] if ends else text


def tax_stage2(e, documents):
    tax = e['tax_terms']
    assert tax['investor_scope'] == 'Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
    assert tax['account_tax_deduction_verified'] is False
    text = natural_tax_text(tax, documents, e['implementation_source_id'])
    derived_initial = False
    if '暂不扣缴' in text:
        initial = '0'
    elif re.search(r'(?:先按|暂按|将按)5%', text):
        initial = '0.05'
    else:
        assert '暂按25%计入应纳税所得额' in text and '适用20%的税率' in text
        initial = str(D('0.25')*D('0.2')); derived_initial = True
    assert D(tax['initial_withholding_rate']) == D(initial)
    assert tax['initial_withholding_basis'] == ('DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if derived_initial else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING')
    short_bands = '1个月以内' in text
    if not short_bands:
        assert tax['final_rates'] is None and tax['final_rates_basis'] == 'UNKNOWN_SHORT_MEDIUM_BANDS'
        assert tax['partial_final_rates'] == {'over_one_year': '0.05'}
        assert '超过1年' in text and '按25%计入应纳税所得额' in text and '适用20%的税率' in text
    else:
        direct = re.search(r'实际税负为(?:股息红利所得的)?10%', text) is not None
        assert ('20%' in text and direct) or ('50%计入应纳税所得额' in text and '统一适用20%的税率' in text)
        long_rate = '0' if ('暂免征' in text) else '0.05'
        if long_rate == '0.05':
            assert re.search(r'持股期限超过1年.{0,35}实际税负为5%', text)
        expected = dict(one_month_inclusive='0.2', over_one_month_through_one_year_inclusive='0.1', over_one_year=long_rate)
        assert tax['final_rates'] == expected and tax['partial_final_rates'] == {}
        assert tax['final_rates_basis'] == ('EXPLICIT_ANNOUNCED_FINAL_TAX_RATES' if direct else 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE')
    net = tax['initial_net_cash_per_share_announced']
    if net is not None:
        assert re.search(r'(?:每股派发现金(?:红利)?(?:为人民币|人民币|为)?|派发现金红利为每股)' + re.escape(net) + r'元', text), ('initial net', e['index'])
    if tax['final_net_cash_per_share_announced'] is not None:
        assert tax['final_rates'] is not None
        for band, value in tax['final_net_cash_per_share_announced'].items():
            assert value in text and D(value) == D(e['fields']['gross_cash_per_share']['value'])*(1-D(tax['final_rates'][band]))
        assert tax['final_net_cash_per_share_announced'] == {'one_month_inclusive': '0.104', 'over_one_month_through_one_year_inclusive': '0.117', 'over_one_year': '0.13'}
    # A cash amount and tax bands do not certify the mixed bonus/transfer tax base.
    assert tax['bonus_tax_basis_per_share'] is None
    assert tax['supplement_per_share_announced'] is None and tax['supplement_per_share_derived'] is None
    if tax['capital_transfer_tax_status'] == 'NO_TAX_EXPLICIT_ISSUER_STATEMENT':
        clause = ''.join(span(q, documents) for q in tax['capital_transfer_tax_evidence'])
        assert '股本溢价发行形成的资本公积金' in clause and '本次资本公积金转增股本不扣税' in clause
    else:
        assert tax['capital_transfer_tax_status'] == 'UNKNOWN' and tax['capital_transfer_tax_evidence'] == []


def verify_stage2_event(e, original):
    assert all(e[k] == original[k] for k in ['index', 'symbol', 'record_date', 'ex_date', 'source_id', 'documents'])
    documents = {d['announcement_id']: d for d in original['documents']}
    implementation = e['implementation_source_id']
    assert documents[implementation]['source_role'] == 'IMPLEMENTATION'
    assert '权益分派实施公告' in documents[implementation]['title'] or '实施公告' in documents[implementation]['title']
    for name in RATIOS:
        ratio_stage2(name, e['fields'][name], documents, implementation)
    for name in CLOCKS:
        clock_stage2(name, e['fields'][name], e, documents)
    tax_stage2(e, documents)
    # Every reviewed event retains an uncertified applicable ratio or share clock.
    assert any(e['fields'][k]['status'] == 'UNKNOWN' for k in RATIOS+CLOCKS)
    assert e['issuer_terms_complete'] is False and e['primary_terms_reviewed'] is False
    assert e['visual_reviewed'] is True and e['review_notes']
    for k in ['actual_account_allocation_verified', 'actual_tax_payment_verified', 'books_posted', 'new_pnl_computed', 'full_strategy_replay_qualified']:
        assert e[k] is False
    for q in e['allocation_rounding_evidence']:
        text = span(q, documents)
        assert '不足一股' in text and '电脑抽签派送' in text
    for a in e['excluded_roles']:
        text = ''.join(span(q, documents) for q in a['evidence'])
        assert a['role'] == 'SHAREHOLDER_TRANSFER_NOT_DISTRIBUTION' and a['value'] in text
        source = documents[a['announcement_id']]
        assert '股东权益变动' in source['title'] and a['announcement_id'] != implementation
    for c in e['source_conflicts']:
        text = ''.join(span(q, documents) for q in c['evidence'])
        assert c['kind'] == 'ISSUER_TABLE_ARITHMETIC_INCONSISTENCY_NOT_CORRECTED'
        assert c['original_bonus_count'] == '29921996' and '29,921,996' in text
        assert 29921996+149624331 != 448872994 and c['allocation_from_table_allowed'] is False
    # Binding the expected anomaly membership also detects silently dropped warnings.
    assert bool(e['source_conflicts']) == (e['index'] == 17)
    assert bool(e['excluded_roles']) == (e['index'] == 18)
    assert bool(e['allocation_rounding_evidence']) == (e['index'] == 9)


def audit_stage2():
    spec = registered('9c6e4ec', 'research/asr_v26_stage2_review.json')
    contract = registered('9110a91', 'research/asr_v26_stage2_contract.json')
    for mapping in [spec['frozen_sha256'], contract['files_sha256']]:
        for p, digest in mapping.items():
            assert sha(ROOT/p) == digest, p
    prior = load(spec['prior_progress'])
    indices = [e['index'] for e in prior if e['review_state'] == 'UNREVIEWED'][:20]
    assert indices == spec['stage2_event_indices'] == list(range(20))
    pack = load('reports_v3/asr_v26/stage2/visual_pack.json')
    review = load('reports_v3/asr_v26/stage2/source_review.json')
    sheets = load('reports_v3/asr_v26/stage2/reading_sheets.json')
    events = {e['index']: e for e in load(spec['event_file'])}
    originals = {d['announcement_id']: d for d in load(spec['document_file'])}
    assert [e['index'] for e in pack] == [e['index'] for e in review['events']] == indices
    assert sha(PUB/'visual_pack.json') == review['visual_pack_sha256']
    assert sha(PUB/'reading_sheets.json') == review['reading_sheets_sha256']
    page_count = 0
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        for original, e in zip(pack, review['events']):
            source = events[e['index']]
            assert all(original[k] == source[k] for k in ['index', 'symbol', 'record_date', 'ex_date', 'source_id'])
            assert [d['announcement_id'] for d in original['documents']] == source['document_ids']
            flat = []
            for doc in original['documents']:
                saved = originals[doc['announcement_id']]
                for k in ['title', 'source_role', 'source_file', 'source_sha256']:
                    assert doc[k] == saved[k]
                assert sha(ROOT/doc['source_file']) == doc['source_sha256']
                texts = [p.extract_text() or '' for p in PdfReader(ROOT/doc['source_file']).pages]
                assert texts == load(saved['text_file'])['pages'] == [p['text'] for p in doc['pages']]
                with pymupdf.open(ROOT/doc['source_file']) as pdf:
                    assert len(pdf) == len(doc['pages'])
                    for n, p in enumerate(doc['pages'], 1):
                        assert p['page'] == n and hashlib.sha256(p['text'].encode()).hexdigest() == p['text_sha256']
                        rendered = tmp/'page.png'
                        pdf[n-1].get_pixmap(matrix=pymupdf.Matrix(1.4, 1.4), alpha=False).save(rendered)
                        assert sha(rendered) == sha(ROOT/p['image_file']) == p['image_sha256']
                        flat.append({k: p[k] for k in ['page', 'image_file', 'image_sha256']} | dict(announcement_id=doc['announcement_id']))
                        page_count += 1
            selected = [s for s in sheets if s['index'] == e['index']]
            assert e['reading_sheets'] == selected and sum(len(s['pages']) for s in selected) == len(flat)
            assert [p for s in selected for p in s['pages']] == flat
            for s in selected:
                images = [Image.open(ROOT/p['image_file']).convert('RGB') for p in s['pages']]
                w, h = max(i.width for i in images), max(i.height for i in images)
                canvas = Image.new('RGB', (2*w, ((len(images)+1)//2)*h), '#bbbbbb')
                for n, im in enumerate(images):
                    canvas.paste(im, ((n % 2)*w, (n//2)*h))
                canvas.save(tmp/'sheet.png')
                assert sha(tmp/'sheet.png') == sha(ROOT/s['image_file']) == s['image_sha256']
            verify_stage2_event(e, original)
    assert len(pack) == 20 and len(sheets) == 22 and page_count == 73
    assert review['status'] == 'PAPER_ONLY_BLOCKED' and review['qualified_win_rate'] is None and review['network_requests'] == 0
    assert review['full216_review_complete'] is False
    return dict(status='PASS_STAGE2_ISSUER_FIELDS_NOT_SETTLEMENT', audited_at=datetime.now(timezone.utc).isoformat(),
                independent_code_path=True, external_review='NOT_USED_USER_REQUEST',
                frozen_inputs_checked=len(spec['frozen_sha256']), frozen_review_files_checked=len(contract['files_sha256']),
                events=20, documents=sum(len(e['documents']) for e in pack), pages_reextracted_and_rerendered=page_count, sheets_reassembled=len(sheets),
                ratios_verified=sum(e['fields'][k]['value'] is not None for e in review['events'] for k in RATIOS),
                clocks_verified=sum(e['fields'][k]['value'] is not None for e in review['events'] for k in CLOCKS),
                unresolved_source_arithmetic_conflicts=1, excluded_shareholder_transfer_documents=1,
                new_issuer_complete_events=0, new_settlement_passes=0, new_pnl_computed=False, qualified_win_rate=None,
                network_requests=0, source_sha256={Path(__file__).name: sha(Path(__file__))},
                reviewed_evidence_sha256={str(p.relative_to(ROOT)): sha(p) for p in [PUB/'source_review.json', PUB/'visual_pack.json', PUB/'reading_sheets.json']})


if __name__ == '__main__':
    target = PUB/'evidence_audit.json'
    assert not target.exists(), 'Do not overwrite audit receipt'
    result = audit_stage2()
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(result)
