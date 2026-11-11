"""Validate second-batch issuer clauses without importing their transcription."""
from decimal import Decimal as D
import re

from audit_term_review_v26 import RATIOS, CLOCKS, span, source_quote, verify_clock, dates
from asr_source_terms_v30 import ratio as standard_ratio, SCOPE

ZERO_CLAUSES = {
    '2019年度,公司不派送红股或转增股本',
    '公司本次仅进行现金红利分配,无送股和转增股份',
    '本次利润分配方案仅进行现金红利分配,不涉及送转股或转增',
}
BANDS = ['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def ratio(name, f, documents, ident):
    if f['status'] == 'UNKNOWN':
        return standard_ratio(name,f,documents,ident)
    text = source_quote(f,documents)
    if f['method'] == 'EXPLICIT_NEGATIVE':
        assert name in RATIOS[1:] and text in ZERO_CLAUSES
        assert (f['value'],f['unit_shares'],f['literal_amount']) == ('0',1,'0')
    elif f['method'] == 'EXPLICIT_SHARED_PER_TEN_UNIT':
        assert name == 'transfer_per_share'
        m = re.fullmatch(r'向全体股东每10股派发现金红利\d+(?:\.\d+)?元\(含税\),转增(\d+(?:\.\d+)?)股',text); assert m
        assert f['unit_shares'] == 10 and f['literal_amount'] == m[1] and D(f['value']) == D(m[1])/10
    elif f['method'] == 'EXPLICIT_A_SHARE_PRETAX_HEADING':
        assert name == 'gross_cash_per_share'
        m = re.fullmatch(r'A股每股现金红利\(税前\)(\d+(?:\.\d+)?)元',text); assert m
        assert f['unit_shares'] == 1 and f['literal_amount'] == m[1] and D(f['value']) == D(m[1])
    else:
        return standard_ratio(name,f,documents,ident)
    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class'] == 'A'
    assert f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL' and f['evidence']
    assert all(q['announcement_id'] == ident for q in f['evidence'])


def clock(name, f, e, documents):
    if f['status'] == 'UNKNOWN':
        assert f['value'] is None and f['evidence'] == [] and f['reason']; return
    text = ''.join(span(q,documents) for q in f['evidence'])
    assert f['evidence'] and all(q['announcement_id'] == e['implementation_source_id'] for q in f['evidence'])
    if f['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
        assert name in CLOCKS[1:] and f['value'] is None and text in ZERO_CLAUSES
        assert all(e['fields'][k]['value'] == '0' for k in RATIOS[1:]); return
    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['method'] == 'EXPLICIT_SOURCE_CLAUSE'
    assert f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
    if '股份类别股权登记日' in text:
        verify_clock(name,f,e,documents); return
    if name == 'share_credit_date_announced':
        assert re.fullmatch(r'公司所分派股份于\d{4}年\d+月\d+日上海证券交易所收市后直接计入公司股东账户',text)
    else:
        label = r'(?:A股)?现金红利发放日' if name == CLOCKS[0] else r'新增(?:无限售条件流通股份上市(?:流通)?日|股份可上市流通日)'
        assert re.fullmatch(label+r'[:：]?\d{4}年\d+月\d+日',text)
    assert dates(text) == [f['value']]


def personal_section(text):
    # Explicit A-share headings keep the B-share personal block out of scope.
    if 'A股股东的现金红利发放' in text:
        text = text.split('A股股东的现金红利发放',1)[1]
    match = re.search(r'(?:对于[^。;；]{0,70}?(?:自然人股东|个人股东|自然人投资者)|A股的自然人股东|持有公司(?:A股|股份|股票)的(?:自然人股东|个人股东))',text)
    assert match, 'Missing applicable natural-person paragraph'
    text = text[match.start():]
    stop = re.search(r'(?:\([2-9]\)|[4-9]、)(?:对于|对|持有|属于|境外)|合格境外机构投资者|B股股东的现金红利发放',text)
    return text[:stop.start()] if stop else text


def tax_terms(e, documents):
    t = e['tax_terms']; ident = e['implementation_source_id']
    assert t['investor_scope'] == SCOPE and t['account_tax_deduction_verified'] is False
    assert t['evidence'] and all(q['announcement_id'] == ident for q in t['evidence'])
    text = personal_section(''.join(span(q,documents) for q in t['evidence']))
    initial = '0' if re.search(r'暂不(?:代扣代缴|扣缴)(?:个人)?所得税',text) else '0.05'
    if initial == '0.05':
        assert re.search(r'(?:先按(?:照)?|暂按)5%',text)
    assert t['initial_withholding_rate'] == initial
    assert t['initial_withholding_basis'] == 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    explicit = re.findall(r'实际(?:税(?:负(?:比率)?|率)|计征税率)为(?:股息红利所得的)?(\d+)%',text)
    table = '公司本次每股股息红利对应税款' in text
    if table:
        assert '1个月以内(含1个月)全额计入20%0.1元' in text
        assert '1个月以上至1年(含1年)50%计入10%0.05元' in text
        basis = 'EXPLICIT_ANNOUNCED_TAX_TABLE'
    elif {'20','10'} <= set(explicit):
        basis = 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'
    elif '全额计入应纳税所得额' in text and '暂减按50%计入应纳税所得额' in text:
        assert '上述所得统一适用20%的税率计征个人所得税' in text
        basis = 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE'
    else:
        assert e['index'] == 44 and not explicit
        basis = 'UNKNOWN'
    assert t['final_rates_basis'] == basis
    if basis == 'UNKNOWN':
        assert t['final_rates'] is None
    else:
        assert re.search(r'1个月(?:以)?内\(含1个月\)',text) and '1个月以上至1年' in text
        exempt = '暂免征' in text
        if not exempt: assert '5' in explicit
        assert t['final_rates'] == dict(zip(BANDS,['0.2','0.1','0' if exempt else '0.05']))
    net = t['initial_net_cash_per_share_announced']
    if e['index'] in [47,56]:
        assert net is None and t['initial_net_cash_evidence'] == []
    elif e['index'] == 50:
        quoted = ''.join(span(q,documents) for q in t['initial_net_cash_evidence'])
        assert all(q['announcement_id'] == ident for q in t['initial_net_cash_evidence'])
        assert quoted == '每股派发现金红利(扣税后):个人股东和证券投资基金股东红利为人民币0.052元'
        assert net == '0.052'
    else:
        assert net is not None and t['initial_net_cash_evidence'] == []
        # Only the initial paragraph supports initial cash; final tax-band amounts do not.
        initial_text = text.split('具体实际税负',1)[0] if e['index'] == 62 else text
        pattern = r'(?:每股(?:实际)?(?:派发|发放)现金红利(?:为)?(?:人民币)?|(?:实际)?派发现金红利为每股(?:人民币)?)'+re.escape(net)+'元'
        assert re.search(pattern,initial_text), ('No initial personal literal',e['index'],net)
        if initial == '0': assert D(net) == D(e['fields']['gross_cash_per_share']['value'])
    final = t['final_net_cash_per_share_announced']
    assert (final is not None) == (e['index'] == 62)
    if final is not None:
        assert set(final) == set(BANDS)
        for band,amount in final.items():
            assert D(amount) == D(e['fields']['gross_cash_per_share']['value'])*(1-D(t['final_rates'][band]))
            assert re.search(r'(?:现金红利为每股|红利为每股)'+re.escape(amount)+'元',text)
    supplement = t['supplement_per_share_announced']
    assert (supplement is not None) == (e['index'] == 55)
    if supplement is not None:
        assert '先进先出' in text
        assert supplement == dict(zip(BANDS,['0.1','0.05','0']))
        assert '每股补缴税款0.05元' in text and '每股补缴税款0.1元' in text
        assert all(D(supplement[k]) == D(e['fields']['gross_cash_per_share']['value'])*D(t['final_rates'][k]) for k in BANDS)
    assert t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None
    assert t['capital_transfer_tax_status'] == 'UNKNOWN' and t['capital_transfer_tax_evidence'] == []


def verify_event(e, original):
    for k in ['index','symbol','record_date','ex_date','source_id','documents']:
        assert e[k] == original[k], k
    docs = {d['announcement_id']:d for d in original['documents']}
    ident = e['implementation_source_id']; assert ident == e['source_id'] and docs[ident]['source_role'] == 'IMPLEMENTATION'
    for k in RATIOS: ratio(k,e['fields'][k],docs,ident)
    for k in CLOCKS: clock(k,e['fields'][k],e,docs)
    tax_terms(e,docs)
    complete = (all(e['fields'][k]['value'] == '0' for k in RATIOS[1:])
                and e['fields'][RATIOS[0]]['value'] is not None and e['fields'][CLOCKS[0]]['value'] is not None
                and all(e['fields'][k]['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES' for k in CLOCKS[1:]))
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    assert e['visual_reviewed'] is True and e['review_notes'] and e['allocation_rounding_evidence'] == []
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:
        assert e[k] is False
    assert bool(e['source_conflicts']) == (e['index'] == 44)
    for c in e['source_conflicts']:
        assert c['kind'] == 'ANNOUNCED_CREDIT_PRECEDES_EX_DATE_NOT_CORRECTED' and c['announced_credit'] == '2014-04-22'
        assert c['account_credit_verified'] is False
        assert c['evidence'] == e['fields']['share_credit_date_announced']['evidence']
    expected = 'B_SHARE_USD_CASH_NOT_A_SHARE_CNY' if e['index'] in [47,48,49,56] else 'VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND' if e['index'] in [53,58] else 'TAX_LIABILITY_NOT_CASH_DIVIDEND' if e['index'] == 55 else None
    assert [r['role'] for r in e['excluded_roles']] == ([expected] if expected else [])
    for r in e['excluded_roles']:
        text = ''.join(span(q,docs) for q in r['evidence'])
        assert all(v in text for v in r['value'].split('/'))
        if expected.startswith('B_SHARE'): assert 'B股' in text and '美元' in text
        if expected.startswith('VIRTUAL'): assert '虚拟分派' in text and '≈'+r['value'] in text
        if expected.startswith('TAX_LIABILITY'): assert '对应税款' in text
    return complete
