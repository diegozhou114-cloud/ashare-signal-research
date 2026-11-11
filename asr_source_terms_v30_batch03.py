"""Validate available-source clauses and preserve the non-PDF evidence gap."""
from decimal import Decimal as D
import re

from audit_term_review_v26 import RATIOS, CLOCKS, span, source_quote, verify_clock, dates
from asr_source_terms_v30 import ratio as standard_ratio, SCOPE

ZERO_CLAUSES = {'公司本次仅进行现金红利分配,不送股,不转增股本',
                '公司本次仅进行现金红利分配,无送股和转增分配'}
BANDS = ['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def ratio(name,f,documents,ident):
    if f['status'] == 'UNKNOWN': return standard_ratio(name,f,documents,ident)
    text = source_quote(f,documents)
    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class'] == 'A'
    assert f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL' and f['evidence']
    assert all(q['announcement_id'] == ident for q in f['evidence'])
    if f['method'] == 'EXPLICIT_NEGATIVE':
        assert name in RATIOS[1:] and text in ZERO_CLAUSES
        assert (f['value'],f['unit_shares'],f['literal_amount']) == ('0',1,'0'); return
    assert name == RATIOS[0]
    if f['method'] == 'EXPLICIT_A_SHARE_CNY_PRETAX_HEADING':
        m = re.fullmatch(r'A股每股现金红利人民币(\d+(?:\.\d+)?)元\(含税\)',text)
        assert m; unit,amount = 1,m[1]
    else:
        assert f['method'] == 'EXPLICIT_PER_UNIT'
        m = re.fullmatch(r'每(10|1)?股派(?:发)?现金(?:红利|股利)(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币)?\((?:含税|税前)\)',text)
        assert m,(name,text); unit,amount = int(m[1] or 1),m[2]
    assert (f['unit_shares'],f['literal_amount']) == (unit,amount)
    assert D(f['value']) == D(amount)/unit > 0


def clock(name,f,e,documents):
    if f['status'] == 'UNKNOWN':
        assert f['value'] is None and f['evidence'] == [] and f['reason']; return
    text = ''.join(span(q,documents) for q in f['evidence'])
    assert f['evidence'] and all(q['announcement_id'] == e['implementation_source_id'] for q in f['evidence'])
    if f['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
        assert name in CLOCKS[1:] and f['value'] is None and text in ZERO_CLAUSES
        assert all(e['fields'][k]['value'] == '0' for k in RATIOS[1:]); return
    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['method'] == 'EXPLICIT_SOURCE_CLAUSE'
    assert f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
    if '股份类别股权登记日' in text: verify_clock(name,f,e,documents); return
    assert name == CLOCKS[0]
    assert re.fullmatch(r'(?:除息日和)?现金红利发放日[:：]?\d{4}年\d+月\d+日',text)
    assert dates(text) == [f['value']]


def personal_section(text):
    if '扣税说明' in text: text = text.split('扣税说明',1)[1]
    if '股息红利所得税扣缴' in text: text = text.split('股息红利所得税扣缴',1)[1]
    start = re.search(r'(?:对于|对|持有|从公开发行和转让市场|通过公开发行和转让市场)[^。;；]{0,100}?(?:自然人股东|个人股东)',text)
    assert start,'No applicable personal paragraph'
    text = text[start.start():]
    stop = re.search(r'(?:\([2-9]\)|[2-9][.、])(?=(?:对于|对持有|持有公司股份的合格|根据《中华人民共和国企业))|对于[^。;；]{0,70}合格境外机构投资者|对持有限售条件',text)
    return text[:stop.start()] if stop else text


def initial_amounts(text):
    # Final holding-period amounts are not initial cash receipts.
    text = text.split('具体实际税负',1)[0]
    pattern = r'(?:每股(?:实际)?(?:派发|发放)现金(?:红利|股息)(?:为)?(?:税前)?(?:人民币)?|(?:实际)?(?:派发|发放)现金(?:红利|股息)(?:为)?每股(?:人民币)?|实际派发每股现金红利(?:人民币)?|现金红利按照每股)(\d+(?:\.\d+)?)元'
    return set(re.findall(pattern,text))


def tax_terms(e,documents):
    t = e['tax_terms']; ident = e['implementation_source_id']
    assert t['investor_scope'] == SCOPE and t['account_tax_deduction_verified'] is False
    assert t['evidence'] and all(q['announcement_id'] == ident for q in t['evidence'])
    text = personal_section(''.join(span(q,documents) for q in t['evidence']))
    temporary = re.search(r'暂不(?:代为扣缴|代扣代缴|扣缴)(?:其)?(?:个人)?所得税',text)
    initial = '0' if temporary else '0.05'
    if not temporary: assert re.search(r'(?:先按|暂按|暂由公司统一按)5%',text)
    assert t['initial_withholding_rate'] == initial
    assert t['initial_withholding_basis'] == 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    explicit = set(re.findall(r'实际税(?:负|率)(?:为)?(\d+)%',text))
    if {'20','10'} <= explicit:
        basis = 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'
    else:
        assert '全额计入应纳税所得额' in text and '暂减按50%计入应纳税所得额' in text
        assert '上述所得统一适用20%的税率计征' in text
        basis = 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE'
    assert t['final_rates_basis'] == basis
    assert re.search(r'1个月(?:以)?内',text) and '1个月以上至1年' in text
    exempt = '免征收个人所得税' in text or '暂免征收所得税' in text
    if not exempt: assert '5' in explicit
    assert t['final_rates'] == dict(zip(BANDS,['0.2','0.1','0' if exempt else '0.05']))
    amounts = initial_amounts(text); assert len(amounts) <= 1,amounts
    assert t['initial_net_cash_per_share_announced'] == next(iter(amounts),None),(e['index'],amounts)
    assert t['initial_net_cash_evidence'] == []
    if amounts and initial == '0': assert D(next(iter(amounts))) == D(e['fields'][RATIOS[0]]['value'])
    final = t['final_net_cash_per_share_announced']; assert (final is not None) == (e['index'] == 82)
    if final:
        assert set(final) == set(BANDS)
        final_text = text.split('具体实际税负',1)[1]
        literal = re.findall(r'每股实际派发现金红利(\d+(?:\.\d+)?)元',final_text)
        assert list(final.values()) == literal
        assert all(D(v) == D(e['fields'][RATIOS[0]]['value'])*(1-D(t['final_rates'][k])) for k,v in final.items())
    assert t['supplement_per_share_announced'] is t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None
    assert t['capital_transfer_tax_status'] == 'UNKNOWN' and t['capital_transfer_tax_evidence'] == []


def verify_event(e,original):
    for k in ['index','symbol','record_date','ex_date','source_id','documents']: assert e[k] == original[k],k
    docs = {d['announcement_id']:d for d in original['documents']}; ident = e['implementation_source_id']
    assert ident == e['source_id'] and docs[ident]['source_role'] == 'IMPLEMENTATION' and docs[ident]['source_available']
    unavailable = [d['announcement_id'] for d in original['documents'] if not d['source_available']]
    assert e['unavailable_source_ids'] == unavailable
    assert e['all_associated_documents_reviewed'] is (not unavailable)
    assert e['visual_review_scope'] == 'AVAILABLE_PDF_PAGES_ONLY'
    assert original['all_associated_documents_readable'] is (not unavailable)
    for name in RATIOS: ratio(name,e['fields'][name],docs,ident)
    for name in CLOCKS: clock(name,e['fields'][name],e,docs)
    tax_terms(e,docs)
    complete = (not unavailable and all(e['fields'][k]['value'] == '0' for k in RATIOS[1:])
                and all(e['fields'][k]['value'] is not None for k in [RATIOS[0],CLOCKS[0]])
                and all(e['fields'][k]['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES' for k in CLOCKS[1:]))
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    assert e['visual_reviewed'] is True and e['review_notes'] and e['allocation_rounding_evidence'] == []
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']: assert e[k] is False
    expected = ('HKD_DECLARED_INTERIM_OR_ANNUAL_NOT_CURRENT_A_CNY' if e['index'] == 68 else
                'EARLIER_PLAN_OR_CONVERTIBLE_STATUS_NOT_STOCK_STATUS' if e['index'] in [71,81] else
                'DILUTED_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND' if e['index'] in [74,83,85] else None)
    assert [r['role'] for r in e['excluded_roles']] == ([expected] if expected else [])
    for r in e['excluded_roles']:
        text = ''.join(span(q,docs) for q in r['evidence']); assert all(v in text for v in r['value'].split('/'))
        if expected.startswith('HKD'): assert '港元' in text and any(q['announcement_id'] == ident for q in r['evidence'])
        if expected.startswith('EARLIER'):
            assert all(docs[q['announcement_id']]['source_role'] == 'SUPPLEMENTARY' for q in r['evidence'])
            assert '转股' in text and '停止' in text
        if expected.startswith('DILUTED'):
            assert '总股本' in text and '现金红利' in text and all(q['announcement_id'] == ident for q in r['evidence'])
    assert bool(e['source_conflicts']) == (e['index'] == 80)
    for c in e['source_conflicts']:
        assert c['kind'] == 'MEETING_DISCLOSURE_YEAR_INCONSISTENCY_NOT_CORRECTED'
        assert (c['announced_meeting'],c['announced_disclosure']) == ('2014-06-18','2013-06-19')
        text = ''.join(span(q,docs) for q in c['evidence'])
        assert '2014年6月18日' in text and '2013年6月19日' in text
    return complete
