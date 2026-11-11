"""Validate batch07 source units, investor scope, mixed actions and conflicts."""
from decimal import Decimal as D
import re

from audit_term_review_v26 import RATIOS, CLOCKS, span, dates
from record_term_review_v26 import norm
from asr_source_terms_v30 import SCOPE

BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def source_quote(f,docs):
    return norm(''.join(span(q,docs) for q in f['evidence']))


def text(doc):
    return norm(''.join(re.sub(r'(?m)^\s*(?:-\s*)?\d+(?:\s*-)?\s*$','',p['text']) for p in doc['pages']))


def zero(name,s):
    if name=='bonus_per_share':return bool(re.search(r'不送(?:红股|股)|送红股0股',s))
    return bool(re.search(r'不(?:进行|以)(?:资本)?公积(?:金)?转增股本|资本公积金不转增股本',s))


def cash_units(s):
    special=re.search(r'每10股送红股(\d+(?:\.\d+)?)股,派(\d+(?:\.\d+)?)元人民币现金\(含税',s)
    if special:return [(10,special[2])]
    return [(10,a) for a in re.findall(r'每10股派(?:发(?:现金(?:红利)?)?)?(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币)?(?:现金)?\(含税',s)]


def ratio(name,f,doc):
    s=text(doc);values=[]
    if name==RATIOS[0]:values=cash_units(s)
    else:
        pattern=r'每10股送红股(\d+(?:\.\d+)?)股' if name==RATIOS[1] else r'以资本公积金向全体股东每10股转增(\d+(?:\.\d+)?)股'
        values=[(10,a) for a in re.findall(pattern,s)]
        if not values and zero(name,s):values=[(1,'0')]
    if not values:
        assert f['value'] is None and f['status']=='UNKNOWN' and f['evidence']==[] and f['reason'];return
    assert len({D(a)/u for u,a in values})==1
    assert f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
    assert f['evidence'] and all(q['announcement_id']==doc['announcement_id'] for q in f['evidence'])
    clause=source_quote(f,{doc['announcement_id']:doc})
    if values==[(1,'0')]:
        assert zero(name,clause) and f['method']=='EXPLICIT_NEGATIVE'
        assert (f['value'],f['unit_shares'],f['literal_amount'])==('0',1,'0')
        assert '本次实施' in s and ('一致' in s or '相符' in s)
    else:
        units=cash_units(clause) if name==RATIOS[0] else [(10,a) for a in re.findall(pattern,clause)]
        assert units==[(f['unit_shares'],f['literal_amount'])] and f['method']=='EXPLICIT_PER_UNIT'
        assert D(f['value'])==D(f['literal_amount'])/f['unit_shares']>0
        assert not any(w in clause.split('(含税',1)[0] for w in ['扣税后','港币','美元'])


def payment(s):
    m=re.search(r'(?:(?:本公司|公司)此次|本次本公司)委托中国结算(?:深圳分公司|公司)代派的(?:A股股东|A股)?(?:现金红利|股息)将于.*?直接划入其资金账户[。.;；]',s)
    assert m,'Incomplete applicable payment sentence'
    if '中国结算公司代派' in m[0]:assert '中国证券登记结算有限责任公司深圳分公司(以下简称“中国结算公司”)' in s
    ds=dates(m[0]);assert len(ds)==1
    return ds[0]


def personal(s):
    m=re.search(r'持有(?:(?:非股改、非(?:首发|新股)限售股及)|(?:首发后限售股、(?:首发后可出借限售股、)?股权激励限售股及))?无限售流通股的个人',s)
    assert m,'Unrestricted personal investor scope missing'
    body=re.split(r';持有|;A股持有|;对于|B股非居民企业',s[m.end():],1)[0]
    initial=re.search(r'先按每10股派(\d+(?:\.\d+)?)元',body)
    assert initial or '暂不扣缴个人所得税' in body
    assert re.search(r'根据先进先出(?:的)?原则',s) and '以投资者证券账户为单位计算持股期限' in s
    small=re.search(r'持股1个月\(含1个月\)以内(?:的)?,每10股补缴税款(\d+(?:\.\d+)?)元',s)
    medium=re.search(r'持股1个月以上至1年\(含1年\)的,每10股补缴税款(\d+(?:\.\d+)?)元',s)
    long=re.search(r'持股超过1年的,(不需(?:要)?补缴税款)',s)
    assert small and medium and long
    return initial[1] if initial else None,[small[1],medium[1]],long[1]


def tax_terms(e,doc):
    t=e['tax_terms'];docs={doc['announcement_id']:doc}
    assert t['source_id']==doc['announcement_id'] and t['investor_scope']==SCOPE
    assert [norm(span(q,docs)) for q in t['evidence']]==[norm(p['text']) for p in doc['pages']]
    amount,supp,long=personal(text(doc));gross=D(e['fields'][RATIOS[0]]['value'])
    initial=dict(unit_shares=10,literal_amount=amount) if amount else None
    assert t['initial_net_cash_announced_units']==initial
    assert t['initial_net_cash_per_share_announced']==(str(D(amount)/10) if amount else None)
    assert t['supplement_announced_units']==dict(unit_shares=10,literal_amounts=dict(zip(BANDS,supp+[None])),over_one_year_clause=long)
    converted=dict(zip(BANDS,[str(D(a)/10) for a in supp]+['0']))
    assert t['supplement_per_share_announced']==converted
    bonus=e['fields'][RATIOS[1]]['value'];transfer=e['fields'][RATIOS[2]]['value']
    mixed_bonus=bonus is not None and D(bonus)>0;mixed_transfer=transfer is not None and D(transfer)>0
    if mixed_bonus:
        assert t['initial_withholding_rate'] is None and t['initial_withholding_basis']=='UNKNOWN_MIXED_CASH_AND_BONUS_TAX_BASE'
        assert t['final_rates'] is None and t['final_rates_basis']=='UNKNOWN_MIXED_CASH_AND_BONUS_TAX_BASE'
    else:
        upfront=(gross-D(amount)/10)/gross if amount else D(0)
        assert D(t['initial_withholding_rate'])==upfront
        assert t['initial_withholding_basis']==('DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if amount else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING')
        if mixed_transfer:
            assert t['final_rates'] is None and t['final_rates_basis']=='UNKNOWN_CASH_AND_CAPITAL_TRANSFER_TAX_SCOPE'
        else:
            assert t['final_rates_basis']=='DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT'
            assert set(t['final_rates'])==set(BANDS)
            assert all(D(t['final_rates'][k])==upfront+D(v)/gross for k,v in converted.items())
    assert t['account_tax_deduction_verified'] is False and t['capital_transfer_tax_status']=='UNKNOWN'
    assert t['initial_net_cash_evidence']==t['capital_transfer_tax_evidence']==[]
    assert t['final_net_cash_per_share_announced'] is t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None


def roles(e,doc):
    expected={154:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1984088')],
      155:[('UNCONFIRMED_HOLDER_PROCESS_NOT_NORMAL_CUSTODY_PAYMENT','2026年9月18日'),('EMPLOYEE_BUYBACK_NOT_ACCOUNT_EXECUTION','4.487')],
      159:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.4971714')],162:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0974204')],
      165:[('PRINTED_MEETING_DATE_NOT_PIT_CERTIFICATION','2012年5月18日'),('UNSUPPORTED_STOCK_ACTION_CONDITIONAL_LISTING','2013年6月6日')],
      166:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0497067/0.0497066')]}.get(e['index'],[])
    assert [(r['role'],r['value']) for r in e['excluded_roles']]==expected
    docs={doc['announcement_id']:doc}
    for r in e['excluded_roles']:
        s=source_quote(r,docs);assert all(v in s for v in r['value'].split('/'))
        if 'DILUTED' in r['role']:assert '除权' in s and '总股本' in s
        elif 'UNCONFIRMED' in r['role']:assert '未确权股东' in s and '12月31日' in s and '办理确权手续' in s
        elif 'BUYBACK' in r['role']:assert '限制性股票' in s and '利息' in s and '回购注销' in s
        elif 'PRINTED' in r['role']:assert '股东大会' in s
        else:assert '所送(转)' in s and '起始交易日' in s and '2013年5月28日' in s
    assert e['source_corrections']==[]
    if e['index']==166:
        assert len(e['source_conflicts'])==1
        c=e['source_conflicts'][0]
        assert c['kind']=='DILUTED_EX_PRICE_INTERNAL_NUMERIC_CONFLICT_NOT_ACTUAL_CASH' and c['resolved'] is False
        assert c['values']==['0.0497067','0.0497066']
        assert [q['page'] for q in c['evidence']]==[1,4]
        s=source_quote(c,docs);assert all(v in s for v in c['values']) and '除权除息' in s
    else:assert e['source_conflicts']==[]
    if e['index'] in [157,160,163,168]:
        s=source_quote(dict(evidence=e['allocation_rounding_evidence']),docs)
        assert all(v in s for v in ['不足1股','尾数由大到小','由系统随机排序派发'])
    else:assert e['allocation_rounding_evidence']==[]


def verify_event(e,original):
    assert all(e[k]==original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    ident=e['implementation_source_id'];doc=next(d for d in original['documents'] if d['announcement_id']==ident)
    assert ident==e['source_id'] and doc['source_role']=='IMPLEMENTATION'
    for name in RATIOS:ratio(name,e['fields'][name],doc)
    complete=all(e['fields'][k]['value']=='0' for k in RATIOS[1:])
    for name in CLOCKS:
        f=e['fields'][name]
        if name==CLOCKS[0] or e['index'] in [157,160,163,168]:
            assert f['value']==e['ex_date'] and f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY'
            assert f['method']=='EXPLICIT_SOURCE_CLAUSE' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
            assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
            s=source_quote(f,{ident:doc})
            if name==CLOCKS[0]:assert payment(s)==f['value']
            else:
                assert dates(s)==[f['value']]
                assert ('直接记入股东证券账户' if name==CLOCKS[1] else '起始交易日') in s
        elif complete:
            assert f['value'] is None and f['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES'
            assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
            s=source_quote(f,{ident:doc});assert all(zero(k,s) for k in RATIOS[1:])
        else:assert f['value'] is None and f['status']=='UNKNOWN' and f['evidence']==[]
    tax_terms(e,doc);roles(e,doc)
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    assert e['visual_reviewed'] is e['all_associated_documents_reviewed'] is True and e['review_notes']
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:assert e[k] is False
    return complete
