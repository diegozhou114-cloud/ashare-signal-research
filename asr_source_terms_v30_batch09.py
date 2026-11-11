"""Validate the last fixed source batch, including adjacent-period and unlock notices."""
import re

from asr_source_terms_v30_batch08 import ratio, tax_terms, zero, source_quote, dates, RATIOS, CLOCKS


def payment(s):
    matches=re.findall(r'(?:本公司|公司)(?:此次|本次)委托(?:中国结算|中国证券登记结算有限责任公司)深圳分公司代派的(?:A股股东|A股)?现金红利将于.*?直接划入其资金账户[。.;；]',s)
    assert len(matches)==1 and '托管' in matches[0]
    found=dates(matches[0]);assert len(found)==1
    return found[0]


def roles(e,docs):
    i=e['index'];ident=e['implementation_source_id']
    expected={195:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0984427'),('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','股权激励限售股')],
      196:[('OTHER_INVESTOR_NET_NOT_PERSONAL_INITIAL','6')],
      197:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.4485744'),('CONVERTIBLE_CONVERSION_PRICE_NOT_ACCOUNT_EXECUTION','22.42/21.97')],
      198:[('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','288,000,000')],199:[('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','230,400,000')],
      205:[('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','613,340,000')],
      209:[('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','首发前限售股')],
      211:[('OTHER_PERIOD_DIVIDEND_NOT_CURRENT_EVENT','1.20/2026年5月27日/2026年5月28日'),('ASSET_PURCHASE_ISSUANCE_PRICE_NOT_ACCOUNT_EXECUTION','26.68/26.56'),('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0996930')],
      213:[('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','730,954,500'),('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','首发前限售股'),('EMPLOYEE_UNLOCK_NOT_CURRENT_SHARE_CREDIT_OR_LISTING','176/1,860,750/2019年6月21日')],
      214:[('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','232,520,957'),('EMPLOYEE_CANCELLATION_NOT_ACCOUNT_ALLOCATION','138,687'),('COMPANY_TABLE_ROUNDING_NOT_ACCOUNT_ALLOCATION','四舍五入')],
      215:[('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','161,196,000')]}.get(i,[])
    assert [(r['role'],r['value']) for r in e['excluded_roles']]==expected
    for r in e['excluded_roles']:
        s=source_quote(r,docs);assert all(v in s for v in r['value'].split('/'))
        source='1225466697' if r['role'] in ['OTHER_PERIOD_DIVIDEND_NOT_CURRENT_EVENT','ASSET_PURCHASE_ISSUANCE_PRICE_NOT_ACCOUNT_EXECUTION'] else '1206360845' if r['role']=='EMPLOYEE_UNLOCK_NOT_CURRENT_SHARE_CREDIT_OR_LISTING' else ident
        assert all(q['announcement_id']==source for q in r['evidence'])
        if 'DILUTED' in r['role']:assert '除权' in s and '总股本' in s
        elif 'SELF_PAYMENT' in r['role']:assert '自行派发' in s
        elif 'OTHER_INVESTOR' in r['role']:assert all(v in s for v in ['香港市场投资者','QFII','资基金每10股派6元','暂不扣缴个人所得税'])
        elif 'CONVERSION_PRICE' in r['role']:assert '可转债转股价格' in s
        elif 'OTHER_PERIOD' in r['role']:assert '2025年度利润分配方案及实施情况' in s and '每10股派1.20元人民币现金' in s
        elif 'ISSUANCE_PRICE' in r['role']:assert '发行股份购买资产的股份发行价格' in s
        elif 'EMPLOYEE_UNLOCK' in r['role']:assert '解除限售' in s and '激励对象' in s
        elif 'CANCELLATION' in r['role']:assert '回购注销' in s and '激励对象9人' in s
        elif 'TABLE_ROUNDING' in r['role']:assert '个别数据加总' in s and '股本结构表为准' in s
        else:assert '每股' in s and '收益' in s and '股本' in s
    assert e['source_corrections']==[]
    if i==197:
        assert len(e['source_conflicts'])==1
        c=e['source_conflicts'][0]
        assert c['kind']=='PRINTED_TOTAL_CAPITAL_AND_UNCHANGED_CLAIM_UNRESOLVED' and c['resolved'] is False
        assert c['values']==['560,903,311','560,906,569']
        s=source_quote(c,docs);assert all(v in s for v in c['values']) and '公司股本总额未发生变化' in s
        assert all(q['announcement_id']==ident and q['page']==1 for q in c['evidence'])
    else:assert e['source_conflicts']==[]
    if i in [198,199,205,213,214,215]:
        q=e['allocation_rounding_evidence'];assert q and all(q['announcement_id']==ident for q in q)
        s=source_quote(dict(evidence=q),docs)
        assert all(v in s for v in ['不足1股','尾数由大到小','由系统随机排序派发'])
        assert re.search(r'在(?:送\(转\)股|转股|转增股份)过程中产生的不足1股',s)
        if i==213:assert all(v in s for v in ['循环进位','零碎股转现金','应另行说明零碎股转现金方案'])
        if i==215:assert '循环进位' in s
    else:assert e['allocation_rounding_evidence']==[]


def verify_event(e,original):
    assert all(e[k]==original[k] for k in ['index','symbol','record_date','ex_date','source_id','documents'])
    ident=e['implementation_source_id'];docs={d['announcement_id']:d for d in original['documents']};doc=docs[ident]
    assert ident==e['source_id'] and doc['source_role']=='IMPLEMENTATION'
    for name in RATIOS:ratio(name,e['fields'][name],doc)
    complete=all(e['fields'][k]['value']=='0' for k in RATIOS[1:])
    for name in CLOCKS:
        f=e['fields'][name]
        if name==CLOCKS[0] or e['index'] in [198,199,205,213,214,215]:
            assert f['value']==e['ex_date'] and f['status']=='SOURCE_VERIFIED_ISSUER_TERMS_ONLY'
            assert f['method']=='EXPLICIT_SOURCE_CLAUSE' and f['share_class']=='A' and f['role']=='CURRENT_IMPLEMENTATION_ACTUAL'
            assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
            s=source_quote(f,docs)
            if name==CLOCKS[0]:assert payment(s)==f['value']
            else:
                assert dates(s)==[f['value']]
                assert ('直接记入股东证券账户' if name==CLOCKS[1] else '起始交易日') in s
        elif complete:
            assert f['value'] is None and f['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES'
            assert f['evidence'] and all(q['announcement_id']==ident for q in f['evidence'])
            s=source_quote(f,docs);assert all(zero(k,s) for k in RATIOS[1:])
        else:assert f['value'] is None and f['status']=='UNKNOWN' and f['evidence']==[]
    tax_terms(e,doc);roles(e,docs)
    assert e['issuer_terms_complete'] is complete and e['primary_terms_reviewed'] is complete
    assert e['visual_reviewed'] is e['all_associated_documents_reviewed'] is True and e['review_notes']
    for k in ['actual_account_allocation_verified','actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified']:assert e[k] is False
    return complete
