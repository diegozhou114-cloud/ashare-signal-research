"""Validate source-only financial semantics. Does not import the transcription script."""
from decimal import Decimal
import re

from audit_term_review_v26 import RATIOS, CLOCKS, span, source_quote, verify_clock, dates

D = Decimal
SCOPE = 'Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'
ZERO_BOTH = '公司本次仅进行现金红利分配,无送股和转增分配'


def ratio(name, f, documents, implementation):
    if f['status'] == 'UNKNOWN':
        assert f['value'] is None and f['evidence'] == [] and f['reason']
        return
    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY'
    assert f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
    assert f['evidence'] and all(q['announcement_id'] == implementation for q in f['evidence'])
    text = source_quote(f, documents)
    if f['method'] == 'EXPLICIT_NEGATIVE':
        allowed = [ZERO_BOTH] if name == 'bonus_per_share' else [ZERO_BOTH, '本年度公司不进行资本公积金转增股本', '不进行资本公积金转增股本']
        assert name in RATIOS[1:] and text in allowed
        assert (f['value'], f['unit_shares'], f['literal_amount']) == ('0', 1, '0')
        return
    if f['method'] == 'EXPLICIT_PRETAX_CASH_HEADING':
        assert name == 'gross_cash_per_share'
        match = re.fullmatch(r'扣税前每股现金红利为(\d+(?:\.\d+)?)元', text)
        assert match
        unit, literal = 1, match[1]
    else:
        assert f['method'] == 'EXPLICIT_PER_UNIT'
        if name == 'gross_cash_per_share':
            pattern = r'每(10|1)?股派发现金(?:红利|股利)(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币)?\(含税\)'
        elif name == 'bonus_per_share':
            pattern = r'每(10|1)?股(?:派送|送)红股(\d+(?:\.\d+)?)股'
        else:
            assert name == 'transfer_per_share' and '资本公积金' in text
            pattern = r'每(10|1)?股转增(\d+(?:\.\d+)?)股'
        match = re.search(pattern, text); assert match, (name, text)
        unit, literal = int(match[1] or 1), match[2]
    assert (f['unit_shares'], f['literal_amount']) == (unit, literal)
    assert D(f['value']) == D(literal)/unit > 0


def clock(name, f, e, documents):
    if f['status'] == 'UNKNOWN':
        assert f['value'] is None and f['evidence'] == []
        return
    if f['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES':
        assert name in CLOCKS[1:] and f['value'] is None
        assert all(e['fields'][k]['value'] == '0' for k in RATIOS[1:])
        assert ''.join(span(q, documents) for q in f['evidence']) == ZERO_BOTH
        return
    assert f['status'] == 'SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['method'] == 'EXPLICIT_SOURCE_CLAUSE'
    assert f['share_class'] == 'A' and f['role'] == 'CURRENT_IMPLEMENTATION_ACTUAL'
    assert f['evidence'] and all(q['announcement_id'] == e['implementation_source_id'] for q in f['evidence'])
    text = ''.join(span(q, documents) for q in f['evidence'])
    if '股份类别股权登记日' in text:
        verify_clock(name, f, e, documents)
    else:
        assert name != 'share_credit_date_announced', 'An undated generic credit or listing clause is insufficient'
        pattern = '现金红利发放日' if name == 'cash_pay_date_announced' else '新增无限售条件流通股份上市日'
        assert text.startswith(pattern) and dates(text) == [f['value']]


def natural_person_text(tax, documents, implementation):
    assert tax['evidence'] and all(q['announcement_id'] == implementation for q in tax['evidence'])
    text = ''.join(span(q, documents) for q in tax['evidence'])
    start = re.search(r'(?:对于|对)[^。;；]{0,70}?(?:自然人股东|个人股东)', text)
    if not start:
        start = re.search(r'个人从公开发行和转让市场取得的上市公司股票', text)
    assert start, 'Missing applicable personal tax scope'
    text = text[start.start():]
    end = re.search(r'(?:\([2-5四五]\)[、,]?(?:对于|对持有|持有|对)|(?:对于|对)[^。;；]{0,50}?(?:QFII|合格境外|有限售条件|机构投资者|香港市场|非居民))', text)
    if end:
        text = text[:end.start()]
    assert '自然人' in text or '个人股东' in text or '个人从公开发行和转让市场' in text
    return text


def tax_terms(e, documents):
    t = e['tax_terms']; assert t['investor_scope'] == SCOPE
    assert t['account_tax_deduction_verified'] is False
    text = natural_person_text(t, documents, e['implementation_source_id'])
    derived = False
    if re.search(r'暂不(?:代扣代缴|扣缴)(?:个人)?所得税', text):
        initial = '0'
    elif re.search(r'(?:先按|暂按|暂时按|暂由公司按)5%', text):
        initial = '0.05'
    else:
        assert '暂按25%计入应纳税所得额' in text and '适用20%的税率' in text
        initial = '0.05'; derived = True
    assert t['initial_withholding_rate'] == initial
    assert t['initial_withholding_basis'] == ('DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if derived else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING')
    table = '公司本次股息红利对应税款' in text
    if table:
        assert re.search(r'1个月以内\(含1个月\)全额计入20%0.32', text)
        assert re.search(r'1个月以上至1年\(含1年\)50%计入10%0.16', text)
    else:
        assert '1个月以内' in text and re.search(r'实际税(?:负|率)为(?:股息红利所得的)?20%', text)
        assert '1个月以上至1年' in text and re.search(r'实际税(?:负|率)为(?:股息红利所得的)?10%', text)
    exempt = '暂免征' in text
    if not exempt:
        assert re.search(r'持股期限超过1年.{0,45}实际税负为(?:股息红利所得的)?5%', text)
    assert t['final_rates'] == dict(one_month_inclusive='0.2', over_one_month_through_one_year_inclusive='0.1', over_one_year='0' if exempt else '0.05')
    assert t['final_rates_basis'] == ('EXPLICIT_ANNOUNCED_TAX_TABLE' if table else 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES')
    net = t['initial_net_cash_per_share_announced']
    if net is not None:
        pattern = r'(?:每股(?:实际)?派发现金(?:红利|股利)?(?:为)?(?:人民币)?|(?:实际)?(?:派发|发放)现金红利(?:为)?每股(?:人民币)?)' + re.escape(net) + '元'
        assert re.search(pattern, text) or ('实际派发现金红利'+net+'元/股') in text, ('No personal initial amount', e['index'], net)
        if initial == '0':
            assert D(net) == D(e['fields']['gross_cash_per_share']['value'])
    else:
        assert e['index'] == 24, 'Do not omit a reviewed explicit initial cash amount'
    if e['index'] == 24:
        assert net is None, 'Do not label a calculated initial amount as an announced literal'
    final = t['final_net_cash_per_share_announced']
    assert (final is not None) == (e['index'] == 33)
    if final is not None:
        for band, amount in final.items():
            assert D(amount) == D(e['fields']['gross_cash_per_share']['value'])*(1-D(t['final_rates'][band]))
            assert '每股实际派发现金红利'+amount+'元' in text
        assert set(final) == set(t['final_rates'])
    # No unknown mixed-share tax basis or actual broker cash is inferred by this review.
    assert t['bonus_tax_basis_per_share'] is None
    assert t['supplement_per_share_announced'] is t['supplement_per_share_derived'] is None
    assert t['capital_transfer_tax_status'] == 'UNKNOWN' and t['capital_transfer_tax_evidence'] == []


def verify_event(e, original):
    for key in ['index', 'symbol', 'record_date', 'ex_date', 'source_id', 'documents']:
        assert e[key] == original[key], key
    documents = {d['announcement_id']: d for d in original['documents']}
    implementation = e['implementation_source_id']
    assert implementation == e['source_id'] and documents[implementation]['source_role'] == 'IMPLEMENTATION'
    for name in RATIOS:
        ratio(name, e['fields'][name], documents, implementation)
    for name in CLOCKS:
        clock(name, e['fields'][name], e, documents)
    tax_terms(e, documents)
    complete = (all(e['fields'][k]['value'] is not None for k in RATIOS)
                and all(e['fields'][k]['value'] == '0' for k in RATIOS[1:])
                and e['fields']['cash_pay_date_announced']['value'] is not None
                and all(e['fields'][k]['status'] == 'NOT_APPLICABLE_EXPLICIT_ZERO_SHARES' for k in CLOCKS[1:]))
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    assert e['visual_reviewed'] is True and e['review_notes']
    for key in ['actual_account_allocation_verified', 'actual_tax_payment_verified', 'books_posted', 'new_pnl_computed', 'full_strategy_replay_qualified']:
        assert e[key] is False, key
    assert e['allocation_rounding_evidence'] == []
    assert bool(e['source_conflicts']) == (e['index'] == 32)
    for c in e['source_conflicts']:
        assert c['kind'] == 'RESTRICTED_SHARE_TAX_WORDING_NOT_CORRECTED'
        assert (c['original_inclusion'], c['original_net']) == ('10%', '0.09892')
        assert c['applicable_to_unrestricted_personal_tax'] is False
        text = ''.join(span(q, documents) for q in c['evidence'])
        assert '暂减按10%计入应纳税所得额' in text and '0.09892元' in text
    expected = {22: 'ASSET_OR_FINANCING_ISSUE_PRICE_NOT_DISTRIBUTION', 24: 'VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND',
                28: 'DISTRIBUTION_RATIO_NOT_BONUS_SHARES', 31: 'UNASSIGNED_HEADLINE_NET_AMOUNTS_NOT_FINAL_PERSONAL_SCHEDULE',
                34: 'TAX_LIABILITY_NOT_CASH_DIVIDEND', 35: 'ASSET_OR_FINANCING_ISSUE_PRICE_NOT_DISTRIBUTION',
                41: 'ASSET_OR_FINANCING_ISSUE_PRICE_NOT_DISTRIBUTION'}
    assert [a['role'] for a in e['excluded_roles']] == ([expected[e['index']]] if e['index'] in expected else [])
    for a in e['excluded_roles']:
        text = ''.join(span(q, documents) for q in a['evidence'])
        assert all(v in text for v in a['value'].split('/'))
        if a['role'].startswith('ASSET_OR_FINANCING'):
            assert all(documents[q['announcement_id']]['source_role'] == 'SUPPLEMENTARY' for q in a['evidence'])
            assert '发行价格' in text and '调整' in text
        elif a['role'].startswith('VIRTUAL_EX_PRICE'):
            assert '总股本' in text and '≈0.7682' in text
        elif a['role'].startswith('TAX_LIABILITY'):
            assert '对应税款' in text
    return complete
