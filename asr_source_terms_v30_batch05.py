"""Check batch05 units, scope, initial deductions and supplementary tax."""
from decimal import Decimal as D
import re

from audit_term_review_v26 import RATIOS, CLOCKS, span, source_quote, verify_clock, dates
from asr_source_terms_v30 import SCOPE
from asr_source_terms_v30_batch04 import personal_section, initial_amounts

BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']


def text(doc):
    from record_term_review_v26 import norm
    return norm(''.join(p['text'] for p in doc['pages']))


def zero_clause(name,s):
    return bool(re.search(r'不送(?:红股|股)',s) if name=='bonus_per_share' else re.search(r'不(?:进行|以)(?:资本)?公积金转增股本',s))


def ratio(name,f,docs,ident):
    source=text(docs[ident]);known=name==RATIOS[0] or zero_clause(name,source)
    if not known:
        assert f['value'] is None and f['status']=='UNKNOWN' and f['evidence']==[] and f['reason'];return
    assert f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
    assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
    s=source_quote(f,docs)
    if name!=RATIOS[0]:
        assert zero_clause(name,s)
        assert f['method']=='EXPLICIT_NEGATIVE' and (f['value'],f['unit_shares'],f['literal_amount'])==('0',1,'0')
        if '股东大会' not in s and '董事会' not in s and not s.startswith('公司本次仅'):
            assert '本次实施的分配方案与' in source or '公司2024年度不送红股' in s
        return
    m=re.search(r'每(10|1)?股派(?:发现金红利)?(?:人民币)?(\d+(?:\.\d+)?)元(?:人民币现金)?[。.]?\(含税',s)
    assert m,(name,s)
    assert f['method']=='EXPLICIT_PER_UNIT' and (f['unit_shares'],f['literal_amount'])==(int(m[1] or 1),m[2])
    assert D(f['value'])==D(m[2])/int(m[1] or 1)>0
    assert not any(w in s for w in ['扣税后','港币','美元'])


def sz_personal(s):
    # Headers between pages are retained in evidence but not financial clauses.
    s=re.sub(r'中国长城科技集团股份有限公司2022-051号公告第2页共3页','',s)
    match=re.search(r'持有(?:非股改、非(?:首发|新股)限售股及|首发后限售股、股权激励限售股及)无限售流通股的个人',s)
    assert match
    head=s[match.start():]
    # Scope ends before securities-fund/B-share/non-resident treatment.
    end=re.search(r';(?:持有|对于)|B股非居民企业',head)
    block=head[:end.start()] if end else head
    supplements=re.findall(r'每10股补缴税款(\d+(?:\.\d+)?)元',s)
    assert len(supplements)==2 and '根据先进先出的原则' in s and '以投资者证券账户为单位计算持股期限' in s
    assert '1个月(含1个月)以内' in s and '1个月以上至1年(含1年)' in s
    assert '持股超过1年的,不需补缴税款' in s
    initial=re.search(r'先按每10股派(\d+(?:\.\d+)?)元',block)
    if not initial:assert '暂不扣缴个人所得税' in block
    return block,initial[1] if initial else None,supplements


def tax_terms(e,docs):
    t=e['tax_terms'];ident=e['implementation_source_id']
    assert t['source_id']==ident and t['evidence'] and all(q['announcement_id']==ident for q in t['evidence'])
    from record_term_review_v26 import norm
    for q in t['evidence']:span(q,docs)
    s=norm(''.join(re.sub(r'(?m)^\s*\d+\s*$','',q['quote']) for q in t['evidence']))
    gross=D(e['fields'][RATIOS[0]]['value'])
    if e['symbol'].startswith('sh'):
        block=personal_section(s)
        assert re.search(r'暂不(?:扣缴|代扣代缴)(?:个人)?所得税',block)
        assert re.search(r'实际税负为(?:股息红利所得的)?20%',block) and re.search(r'实际税负为(?:股息红利所得的)?10%',block)
        assert re.search(r'免征(?:收)?个人所得税',block) and '1个月以内' in block and '1个月以上至1年' in block
        amounts=initial_amounts(block);assert len(amounts)<=1
        initial=(1,next(iter(amounts))) if amounts else None
        supplements=None;upfront=D(0);basis='EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    else:
        block,amount,supplements=sz_personal(s)
        initial=(10,amount) if amount else None
        upfront=(gross-D(amount)/10)/gross if amount else D(0)
        basis='DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if amount else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'
    assert t['investor_scope']==SCOPE and t['account_tax_deduction_verified'] is False
    assert D(t['initial_withholding_rate'])==upfront and t['initial_withholding_basis']==basis
    expected_units=dict(unit_shares=initial[0],literal_amount=initial[1]) if initial else None
    assert t['initial_net_cash_announced_units']==expected_units
    assert t['initial_net_cash_per_share_announced']==(str(D(initial[1])/initial[0]) if initial else None)
    if supplements:
        assert t['supplement_announced_units']==dict(unit_shares=10,literal_amounts=dict(zip(BANDS,supplements+[None])),over_one_year_clause='不需补缴税款')
        converted=dict(zip(BANDS,[str(D(a)/10) for a in supplements]+['0']))
        assert t['supplement_per_share_announced']==converted
        rates={k:str(upfront+D(v)/gross) for k,v in converted.items()}
        assert t['final_rates_basis']=='DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT'
    else:
        assert t['supplement_announced_units'] is t['supplement_per_share_announced'] is None
        rates=dict(zip(BANDS,['0.2','0.1','0']))
        assert t['final_rates_basis']=='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'
    assert set(t['final_rates'])==set(BANDS) and all(D(t['final_rates'][k])==D(v) for k,v in rates.items())
    assert t['initial_net_cash_evidence']==[] and t['capital_transfer_tax_evidence']==[] and t['capital_transfer_tax_status']=='UNKNOWN'
    assert t['final_net_cash_per_share_announced'] is t['supplement_per_share_derived'] is t['bonus_tax_basis_per_share'] is None


def roles(e,docs):
    expected={109:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.16')],
        110:[('EARLIER_CONVERTIBLE_STOP_NOT_FINAL_IMPLEMENTATION','111017')],
        111:[('CONVERTIBLE_CONVERSION_PRICE_NOT_DIVIDEND','11.77/11.63')],
        115:[('FINANCING_PRICE_SUPPLEMENT_NOT_IMPLEMENTATION','9.85/9.82')],
        122:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1689969'),('CONVERTIBLE_STOP_NOT_STOCK_SUSPENSION','127083')],
        123:[('CANCELLED_OWNERSHIP_REPORT_NOT_DIVIDEND_CORRECTION','6,500/6.12%'),('OWNERSHIP_SUPPLEMENT_NOT_DIVIDEND_CORRECTION','6,500/6.12%')],
        127:[('BUYBACK_CAP_NOT_ACCOUNT_EXECUTION','16.00/15.95')]}.get(e['index'],[])
    assert [(r['role'],r['value']) for r in e['excluded_roles']]==expected
    for r in e['excluded_roles']:
        s=''.join(span(q,docs) for q in r['evidence'])
        assert all(v in s for v in r['value'].split('/'))
        if 'DILUTED' in r['role']:assert '总股本' in s and '除权' in s and all(q['announcement_id']==e['implementation_source_id'] for q in r['evidence'])
        elif 'OWNERSHIP' in r['role']:assert '减持' in s and '简式权益变动报告书' in s
        elif 'STOP' in r['role']:assert '转股' in s
        elif 'FINANCING' in r['role']:assert '发行' in s
        elif 'BUYBACK' in r['role']:assert '回购股份价格上限' in s
    assert e['source_conflicts']==e['source_corrections']==[]


def verify_event(e,original):
    assert all(e[k]==original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    docs={d['announcement_id']:d for d in original['documents']};ident=e['implementation_source_id']
    assert ident==e['source_id'] and docs[ident]['source_role']=='IMPLEMENTATION'
    for name in RATIOS:ratio(name,e['fields'][name],docs,ident)
    complete=all(e['fields'][k]['value']=='0' for k in RATIOS[1:])
    for name in CLOCKS:
        f=e['fields'][name]
        if name==CLOCKS[0]:
            assert f['value']==e['ex_date'] and f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY'
            assert f['method']=='EXPLICIT_SOURCE_CLAUSE' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
            assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
            if e['index']==118:
                s=source_quote(f,docs);assert '代派的A股股东红利将于' in s and '直接划入其资金账户' in s and dates(s)==[f['value']]
            else:verify_clock(name,f,e,docs)
        elif complete:
            assert f['value'] is None and f['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES'
            s=''.join(span(q,docs) for q in f['evidence']);assert all(zero_clause(k,s) for k in RATIOS[1:])
            assert all(q['announcement_id']==ident for q in f['evidence'])
        else:assert f['value'] is None and f['status']=='UNKNOWN' and f['evidence']==[]
    tax_terms(e,docs);roles(e,docs)
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    assert e['visual_reviewed'] is e['all_associated_documents_reviewed'] is True
    assert e['review_notes'] and e['allocation_rounding_evidence']==[]
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:assert e[k] is False
    return complete
