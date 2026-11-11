"""Validate batch08 source units, investor scope, mixed actions and conflicts."""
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
    return bool(re.search(r'不(?:进行|以|实施)(?:资本)?公积(?:金)?转增股本|资本公积金不转增股本',s))


def cash_units(s):
    return [(10,a) for a in re.findall(r'每10股派(?:发(?:现金(?:红利)?)?)?(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币)?(?:现金)?[。.]?\(含税',s)]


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
        assert units==[(f['unit_shares'],f['literal_amount'])] and f['method']==('CROSS_PAGE_EXPLICIT_PER_UNIT' if len(f['evidence'])>1 else 'EXPLICIT_PER_UNIT')
        assert D(f['value'])==D(f['literal_amount'])/f['unit_shares']>0
        assert not any(w in clause.split('(含税',1)[0] for w in ['扣税后','港币','美元'])


def payment(s):
    m=re.search(r'(?:本公司|公司)(?:此次|本次)委托中国结算深圳分公司代(?:派|为派发)的(?:A股股东|A股)?(?:现金红利|股息)将于.*?直接划入其资金账户[。.;；]',s)
    assert m,'Incomplete applicable payment sentence'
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
    gap=r'(?:本公司及董事会全体成员保证信息披露的内容真实、准确、完整,没有虚假记载、误导性陈述或重大遗漏。)?'
    medium=re.search(r'持股1个月以上至1年\(含1年\)'+gap+r'的,每10股补缴税款(\d+(?:\.\d+)?)元',s)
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
    expected={176:[('OPTION_EXERCISE_PRICE_NOT_ACCOUNT_EXECUTION','48.99/48.69')],
      178:[('RESTRICTED_EMPLOYEE_DIVIDEND_COLLECTION_NOT_ORDINARY_ACCOUNT','104')],
      179:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1986368')],
      181:[('UNREMOVED_STOCK_CONNECT_TEMPLATE_NOT_ELIGIBILITY','请上市公司根据自身是否属于深股通标的证券')],
      182:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1794179')],184:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0298625')],
      187:[('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','股权激励限售股')],
      191:[('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','首发后限售股、股权激励限售股')],
      192:[('OTHER_SHARE_CLASS_ANNOUNCEMENT_NOT_A_SHARE_PAYMENT','H股股东的权益分派另见本公司H股公告')],
      194:[('RESTRICTED_GRANT_PRICE_NOT_ACCOUNT_EXECUTION','9.05/5.98'),('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','3,158,535,581')]}.get(e['index'],[])
    assert [(r['role'],r['value']) for r in e['excluded_roles']]==expected
    docs={doc['announcement_id']:doc}
    for r in e['excluded_roles']:
        s=source_quote(r,docs);assert all(v in s for v in r['value'].split('/'))
        if 'DILUTED' in r['role']:assert '除权' in s and '总股本' in s
        elif 'OPTION' in r['role']:assert '行权价格' in s
        elif 'EMPLOYEE' in r['role']:assert all(v in s for v in ['限制性股票','代为收取','股权激励对象'])
        elif 'TEMPLATE' in r['role']:assert '保留或删除该类投资者' in s
        elif 'SELF_PAYMENT' in r['role']:assert '自行派发' in s
        elif 'OTHER_SHARE_CLASS' in r['role']:assert 'A股' in s and 'H股' in s
        elif 'GRANT_PRICE' in r['role']:assert '授予价格' in s
        else:assert '每股净收益' in s and '扣除限制性股票' in s
    assert e['source_corrections']==[]
    if e['index'] in [181,190]:
        assert len(e['source_conflicts'])==1
        c=e['source_conflicts'][0];i=e['index']
        assert c['kind']==('PRINTED_SIGNATURE_YEAR_VERSUS_IMPLEMENTATION_UNRESOLVED' if i==181 else 'PRINTED_APPLICATION_YEAR_VERSUS_IMPLEMENTATION_UNRESOLVED') and c['resolved'] is False
        assert c['values']==(['2021年6月6日','2022年6月13日'] if i==181 else ['2018年03月29日','2019年04月09日'])
        s=source_quote(c,docs);assert all(v in s for v in c['values']) and all(q['page']==2 for q in c['evidence'])
    else:assert e['source_conflicts']==[]
    if e['index'] in [183,190,191,193,194]:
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
        if name==CLOCKS[0] or e['index'] in [183,190,191,193,194]:
            assert f['value']==e['ex_date'] and f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY'
            assert f['method']=='EXPLICIT_SOURCE_CLAUSE' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
            assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
            s=source_quote(f,{ident:doc})
            if name==CLOCKS[0]:assert payment(s)==f['value']
            else:
                assert dates(s)==[f['value']]
                assert ('直接记入股东证券账户' if name==CLOCKS[1] else ('新增股份上市日' if e['index']==191 else '起始交易日')) in s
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
