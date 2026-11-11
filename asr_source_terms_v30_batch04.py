"""Validate batch04 issuer clauses, investor scope and the correction chain."""
from decimal import Decimal as D
import re

from audit_term_review_v26 import RATIOS, CLOCKS, span, source_quote, verify_clock
from asr_source_terms_v30 import SCOPE

BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def personal_section(text):
    if '现更正如下' in text:text=text.split('现更正如下',1)[1]
    elif '扣税说明' in text:text=text.split('扣税说明',1)[1]
    # Personal holding-period subclauses remain inside the first investor group.
    stop=re.search(r'(?:\([2-9]\)[、,]?|[2-9][)])[、,]?(?=(?:对于|有限售条件|合格境外机构|香港中央结算))',text)
    text=text[:stop.start()] if stop else text
    assert '自然人股东' in text or '个人股东' in text
    assert '无限售条件' in text or '从公开发行和转让市场' in text
    return text


def initial_amounts(text):
    text=re.split('具体实际税负|具体税负',text,1)[0]
    pattern=r'(?:每股(?:实际)?(?:派发|发放)(?:的)?现金(?:红利|股利)(?:为)?(?:人民币)?|(?:实际)?每股派发现金红利(?:人民币)?|(?:实际)?派发(?:的)?现金(?:红利|股利)(?:为)?每股(?:人民币)?)(\d+(?:\.\d+)?)元'
    return set(re.findall(pattern,text))


def ratio(name,f,docs,ident):
    if f['status']=='UNKNOWN':
        assert f['value'] is None and not f['evidence'] and f['reason'];return
    assert name!='bonus_per_share','No explicit bonus/zero clause in this batch'
    assert f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['method']=='EXPLICIT_PER_UNIT'
    assert f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
    assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
    text=source_quote(f,docs)
    if name=='gross_cash_per_share':
        m=re.fullmatch(r'每(10|1)?股派(?:发|送)现金(?:红利|股利)(?:人民币)?(\d+(?:\.\d+)?)元\(含税\)',text)
    else:
        assert name=='transfer_per_share' and '资本公积' in text
        m=re.search(r'每(10|1)?股转增(?:股本)?(\d+(?:\.\d+)?)股',text)
    assert m,(name,text)
    assert (f['unit_shares'],f['literal_amount'])==(int(m[1] or 1),m[2])
    assert D(f['value'])==D(m[2])/int(m[1] or 1)>0


def tax_terms(e,docs):
    t=e['tax_terms'];ident=t['source_id']
    assert ident==('1208019389' if e['index']==103 else e['implementation_source_id'])
    assert t['evidence'] and all(q['announcement_id']==ident for q in t['evidence'])
    text=personal_section(''.join(span(q,docs) for q in t['evidence']))
    assert t['investor_scope']==SCOPE and t['account_tax_deduction_verified'] is False
    assert re.search(r'暂不(?:扣缴|代扣代缴)(?:个人)?所得税',text)
    assert t['initial_withholding_rate']=='0' and t['initial_withholding_basis']=='EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    explicit=set(re.findall(r'实际税(?:负|率)(?:为)?(\d+)%',text))
    direct={'20','10'}<=explicit
    if not direct:
        assert '全额计入应纳税所得额' in text and '暂减按50%计入应纳税所得额' in text
        assert '上述所得统一适用20%的税率计征' in text
    assert t['final_rates_basis']==('EXPLICIT_ANNOUNCED_FINAL_TAX_RATES' if direct else 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE')
    assert '1个月以内' in text and '1个月以上至1年' in text and re.search(r'免征(?:收)?个人所得税',text)
    assert t['final_rates']==dict(zip(BANDS,['0.2','0.1','0']))
    amounts=initial_amounts(text);assert len(amounts)==1,(e['index'],amounts)
    assert t['initial_net_cash_per_share_announced']==next(iter(amounts))
    assert t['initial_net_cash_evidence']==[]
    assert D(t['initial_net_cash_per_share_announced'])==D(e['fields'][RATIOS[0]]['value'])
    final=t['final_net_cash_per_share_announced']
    assert (final is not None)==(e['index']==100)
    if final:
        tail=text.split('具体实际税负',1)[1]
        literal=re.findall(r'每股实际派发现金红利(\d+(?:\.\d+)?)元',tail)
        assert final==dict(zip(BANDS,literal)) and len(literal)==3
        assert all(D(v)==D(e['fields'][RATIOS[0]]['value'])*(1-D(t['final_rates'][k])) for k,v in final.items())
    assert t['supplement_per_share_announced'] is t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None
    if e['index'] in [99,103]:
        assert t['capital_transfer_tax_status']=='NO_TAX_EXPLICIT_ISSUER_STATEMENT'
        qs=t['capital_transfer_tax_evidence'];assert qs and all(q['announcement_id']==ident for q in qs)
        clause=''.join(span(q,docs) for q in qs)
        assert '溢价' in clause and re.search(r'本次(?:资本公积)?转增股本不扣税',clause)
    else:assert t['capital_transfer_tax_status']=='UNKNOWN' and t['capital_transfer_tax_evidence']==[]


def roles_and_corrections(e,docs):
    i=e['index'];expected=[]
    if i in [98,99,106]:expected.append('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION')
    if i in [93,99,100]:expected.append({93:'INSIDER_SALE_ADJUSTMENT_NOT_ACCOUNT_ALLOCATION',99:'EARLIER_SHARE_BASE_NOTICE_NOT_FINAL_IMPLEMENTATION',100:'CONVERTIBLE_STOP_NOT_STOCK_SUSPENSION'}[i])
    assert [r['role'] for r in e['excluded_roles']]==expected
    for r in e['excluded_roles']:
        text=''.join(span(q,docs) for q in r['evidence']);assert all(v in text for v in r['value'].split('/'))
        if r['role'].startswith('DILUTED'):
            assert r['value']=={98:'0.47821/0.41843',99:'0.1999/0.3998',106:'0.7983/0.3992'}[i]
            assert '总股本' in text and all(q['announcement_id']==e['implementation_source_id'] for q in r['evidence'])
        else:
            assert all(q['announcement_id']!=e['implementation_source_id'] for q in r['evidence'])
            if i==93:assert '减持' in text and r['value']=='13,050,699.2'
            elif i==99:assert r['value']=='101,255,400' and '提示性公告' in text
            else:assert '停止转股' in text and r['value']=='113616'
    assert e['source_conflicts']==[]
    assert len(e['source_corrections'])==(1 if i==103 else 0)
    for c in e['source_corrections']:
        assert c['kind']=='HK_CONNECT_NET_CORRECTED_NOT_PERSONAL_INITIAL'
        assert (c['original_source_id'],c['correction_source_id'])==('1208002176','1208019389')
        assert (c['original_literal'],c['quoted_original_literal'],c['corrected_literal'],c['domestic_person_initial_literal'])==('0.9','0.90','0.45','0.5')
        assert c['correction_publication_time_verified'] is c['applied_to_strategy_signal'] is False
        text=''.join(span(q,docs) for q in c['evidence']);before,after=text.split('现更正如下',1)
        assert '沪港通' in before and '现金红利为0.90元' in before and '现金红利为0.9元' in before
        assert '沪港通' in after and '现金红利为0.45元' in after
        assert '以上更正不改变公司2019年年度权益分派的实施' in after


def verify_event(e,original):
    for k in ['index','symbol','record_date','ex_date','source_id','documents']:assert e[k]==original[k],k
    docs={d['announcement_id']:d for d in original['documents']};ident=e['implementation_source_id']
    assert ident==e['source_id'] and docs[ident]['source_role']=='IMPLEMENTATION'
    assert e['all_associated_documents_reviewed'] is True
    for name in RATIOS:ratio(name,e['fields'][name],docs,ident)
    for name in CLOCKS:
        f=e['fields'][name]
        if f['status']!='UNKNOWN':assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
        verify_clock(name,f,e,docs)
    tax_terms(e,docs);roles_and_corrections(e,docs)
    assert e['fields']['bonus_per_share']['status']=='UNKNOWN'
    assert e['fields']['share_credit_date_announced']['status']=='UNKNOWN'
    assert e['issuer_terms_complete'] is e['primary_terms_reviewed'] is False
    assert e['visual_reviewed'] is True and e['review_notes'] and e['allocation_rounding_evidence']==[]
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:assert e[k] is False
    return False
