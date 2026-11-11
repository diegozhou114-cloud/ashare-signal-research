"""Transcribe the completed fixed-source review; never overwrite earlier evidence."""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal as D
import json

from prepare_source_repair_v33 import ROOT, PUB, REGISTRATION, checked_spec, sha, write_new
from record_term_review_v26 import evidence, field

BANDS = ('one_month_inclusive', 'over_one_month_through_one_year_inclusive', 'over_one_year')
SCOPE = 'Domestic natural person, unrestricted A shares acquired in public issuance/transfer market'


def record():
    spec = checked_spec()
    pack = json.loads((PUB/'visual_pack.json').read_text())
    sheets = json.loads((PUB/'reading_sheets.json').read_text())
    events = []
    for target, original in zip(spec['events'], pack, strict=True):
        i = target['index']; assert original['index'] == i
        prior = next(e for e in json.loads((ROOT/target['source_review']).read_text())['events'] if e['index'] == i)
        docs = {d['announcement_id']:d for d in original['documents']}
        doc = docs[original['source_id']]
        q = lambda page, literal: evidence(doc, page, literal)
        whole = lambda page: q(page, doc['pages'][page-1]['text'])
        if 'fields' in prior:
            e = deepcopy(prior)
        else:
            e = {k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']}
            ratios = prior['field_level_ratios']
            e['fields'] = {k:field(None, []) for k in [*ratios, 'cash_pay_date_announced',
                                                       'share_credit_date_announced', 'first_trading_date_announced']}
            cash = {
                69:(1, 'A股每股现金红利0.1264元（含税）', 1, '0.1264'),
                113:(1, '向全体股东每10股派3.6200元人民币现金（含税', 10, '3.6200'),
                114:(1, '向全体股东每10股派发现金4.084341元（含税）', 10, '4.084341'),
                188:(1, '即每10股派发现金股利人民币2.090081元（含税）', 10, '2.090081'),
                207:(1, '向全体股东按每10股派发现金股利5.001187元（含税）', 10, '5.001187'),
                212:(1, '向全体股东每10股派发现金红利人民币5.971178元（含税）', 10, '5.971178'),
            }
            if i in cash:
                page, literal, unit, amount = cash[i]
                e['fields']['gross_cash_per_share'] = field(ratios['gross_cash_per_share'], [q(page,literal)],
                                                           'EXPLICIT_PER_UNIT', unit, amount)
            zeros = {
                69:(2, '仅进行现金红利分配，不进行资本公积金转增股本和送股'),
                113:(1, '不送红股，不以公积金转增股本'),
                114:(1, '4.084341元（含税），送红股0股，不以公积金转增股本'),
                134:(3, '公司2024年年度不送红股，不以资本公积金转增股本'),
                188:(2, '不转增，不送股'),
            }
            if i in zeros:
                z = [q(*zeros[i])]
                for k in ('bonus_per_share','transfer_per_share'):
                    e['fields'][k] = field('0', z, 'EXPLICIT_NEGATIVE', 1, '0')
                for k in ('share_credit_date_announced','first_trading_date_announced'):
                    e['fields'][k] = dict(value=None, status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',
                        reason='Both share distributions explicitly denied; no new shares', evidence=z)
            if i == 207:
                e['fields']['transfer_per_share'] = field('0.5001187',
                    [q(1,'以资本公积金向全体股东每10股转增5.001187股')], 'EXPLICIT_PER_UNIT', 10, '5.001187')
            if i == 212:
                e['fields']['bonus_per_share'] = field('0.3980785',
                    [q(1,'每10股派送红股3.980785股')], 'EXPLICIT_PER_UNIT', 10, '3.980785')
                e['fields']['transfer_per_share'] = field('0',
                    [q(1,'股，不进行资本公积转增股本。若本次利润分配预案')], 'EXPLICIT_NEGATIVE', 1, '0')
            payment = {
                69:(2,'股份类别股权登记日最后交易日除权（息）日现金红利发放日Ａ股2021/6/28－2021/6/292021/6/29'),
                113:(2,'本公司此次委托中国结算深圳分公司代派的A股股东现金红利将于2025年6月12日通过股东托管证券公司（或其他托管机构）直接划入其资金账户'),
                114:(2,'本公司此次委托中国结算深圳分公司代派的A股股东现金红利将于2021年6月1日通过股东托管证券公司（或其他托管机构）直接划入其资金账户'),
                134:(3,'本公司此次委托中国结算深圳分公司代派的A股股东现金红利将于2025年7月11日通过股东托管证券公司（或其他托管机构）直接划入其资金账户'),
                188:(2,'本公司此次委托中国结算深圳分公司代派的现金红利将于2018年7月30日通过股东托管证券公司（或其他托管机构）直接划入其资金账户'),
                207:(3,'本公司此次委托中国结算深圳分公司代派的A股股东现金红利将于2019年6月18日通过股东托管证券公司（或其他托管机构）直接划入其资金账户'),
                212:(2,'本公司此次委托中国结算深圳分公司代派的A股股东现金红利将于2023年4月17日通过股东托管证券公司（或其他托管机构）直接划入其资金账户'),
            }
            e['fields']['cash_pay_date_announced'] = field(e['ex_date'], [q(*payment[i])])
            if i == 207:
                e['fields']['share_credit_date_announced'] = field('2019-06-18', [q(3,'本次所送（转）股于2019年6月18日直接记入股东证券账户')])
                e['fields']['first_trading_date_announced'] = field('2019-06-18', [q(4,'本次所送（转）的无限售条件流通股的起始交易日为2019年6月18日')])
            if i == 212:
                e['fields']['share_credit_date_announced'] = field('2023-04-17', [q(2,'本次所送股于2023年4月17日直接记入股东证券账户')])
            supplements = {113:('0.7240','0.3620'),114:('0.816868','0.408434'),134:('0.111978','0.055989'),
                           188:('0.418016','0.209008'),207:('1.000237','0.500119'),212:('1.990393','0.995196')}
            net = {69:('0.1264',1),114:('4.084341',10)}.get(i)
            basis = ('EXPLICIT_ANNOUNCED_FINAL_TAX_RATES' if i == 69 else
                     'DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_EXACT_ANNOUNCED_SUPPLEMENT' if i == 113 else
                     'UNKNOWN_ROUNDED_SUPPLEMENT_NO_RATE_CERTIFICATION' if i in [114,188] else
                     'UNKNOWN_CONFLICTING_GROSS' if i == 134 else 'UNKNOWN_MIXED_SHARE_TAX_BASIS')
            pages = {69:[3],113:[1,2],114:[2],134:[2,3],188:[2],207:[2,3],212:[1,2]}[i]
            e['tax_terms'] = dict(investor_scope=SCOPE, source_id=doc['announcement_id'],
                initial_withholding_rate='0', initial_withholding_basis='EXPLICIT_GROSS_EQUALS_INITIAL_NET' if i == 114 else 'EXPLICIT_TEMPORARY_NO_WITHHOLDING',
                final_rates=dict(zip(BANDS,['0.2','0.1','0'])) if i in [69,113] else None,
                final_rates_basis=basis, initial_net_cash_per_share_announced=str(D(net[0])/net[1]) if net else None,
                initial_net_cash_announced_units=dict(literal_amount=net[0],unit_shares=net[1]) if net else None,
                initial_net_cash_evidence=[whole(pages[0])] if net else [],
                supplement_per_share_announced=dict(zip(BANDS,[str(D(v)/10) for v in supplements[i]]+['0'])) if i in supplements else None,
                supplement_announced_units=dict(unit_shares=10,literal_amounts=dict(zip(BANDS,[*supplements[i],None])),
                    over_one_year_clause='不需补缴税款') if i in supplements else None,
                bonus_tax_basis_per_share=None, capital_transfer_tax_status='UNKNOWN',
                capital_transfer_tax_evidence=[], account_tax_deduction_verified=False,
                evidence=[whole(p) for p in pages])
            e.update(excluded_roles=[], source_conflicts=[], source_corrections=[], allocation_rounding_evidence=[],
                     unresolved_gross_amount_conflict=prior['unresolved_gross_amount_conflict'],
                     review_notes=prior['conclusion'])
            # Full source pages retain the context of numbers with other economic roles.
            def role(name, value, document=doc, pages=(1,)):
                e['excluded_roles'].append(dict(role=name, value=value,
                    evidence=[evidence(document,p,document['pages'][p-1]['text']) for p in pages]))
            if i == 69:
                role('ORIGINAL_PLAN_NOT_CURRENT_CASH','1.25',pages=(2,))
                role('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1250',pages=(2,))
            if i == 113:
                role('ANNUAL_TOTAL_NOT_CURRENT_EVENT','6.08')
                role('ALREADY_PAID_INTERIM_NOT_CURRENT_EVENT','2.46')
            if i == 114:
                role('ORIGINAL_PLAN_NOT_CURRENT_CASH','4.00')
                role('OTHER_SHARE_CLASS_CASH_PAYMENT_NOT_A','2021年6月3日',pages=(3,))
                role('EX_PRICE_REFERENCE_NOT_ACCOUNT_DISTRIBUTION','0.4084341/0.3535386/0.42621/0.8295',pages=(3,))
                role('EMPLOYEE_REPURCHASE_NOT_ACCOUNT_EXECUTION','4.00/3.60/7.60/7.20',pages=(3,4))
            if i == 134:
                role('ORIGINAL_PLAN_NOT_CURRENT_CASH','0.56',pages=(2,))
                role('CONVERTIBLE_PRICE_NOT_ACCOUNT_EXECUTION','5.67/5.61',docs['1224071432'],(1,2))
                role('REPURCHASE_LIMIT_NOT_ACCOUNT_EXECUTION','6.69/6.63',docs['1224071433'],(1,2))
                e['source_conflicts'] = [dict(kind='IMPLEMENTATION_GROSS_AMOUNT_CONFLICT_NO_EXPLICIT_CORRECTION',
                    unit_shares=10, literal_values=['0.559889','0.55988'], resolved=False,
                    associated_repetitions_are_not_corrections=True,
                    evidence=[whole(1),whole(2)]+[evidence(d,2,d['pages'][1]['text']) for d in [docs['1224071432'],docs['1224071433']]])]
            if i == 188:
                role('ORIGINAL_PLAN_NOT_CURRENT_CASH','2.09')
                role('ISSUER_TOTAL_PRECISION_NOT_ACCOUNT_ROUNDING','6/7/30',pages=(1,2))
            if i == 207:
                role('ORIGINAL_PLAN_CASH_AND_TRANSFER_NOT_CURRENT','5',pages=(1,))
                role('EMPLOYEE_CANCELLATION_NOT_ACCOUNT_ALLOCATION','31,200',pages=(2,))
                role('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','197,040,366',pages=(4,))
                e['allocation_rounding_evidence'] = [q(3,'在送（转）股过程中产生的不足1股的部分，按小数点后尾数由大到小排序依次向股东派发1股（若尾数相同时则在尾数相同者中由系统随机排序派发），直至实际送（转）股总数与本次送（转）股总数一致。（特别说明：上述说明适用于采用循环进位方式处理A股零碎股的情形，上市公司申请零碎股转现金方式处理零碎股的，应另行说明零碎股转现金方案。）')]
            if i == 212:
                role('ORIGINAL_PLAN_CASH_AND_BONUS_NOT_CURRENT','6/4')
                role('ISSUER_TOTAL_NOT_ACCOUNT_ALLOCATION','56,609,710/56,609,697',pages=(1,3))
                e['allocation_rounding_evidence'] = [q(2,'在送股过程中产生的不足1股的部分，按小数点后尾数由大到小排序依次向股东派发1股（若尾数相同时则在尾数相同者中由系统随机排序派发），直至实际送股总数与本次送股总数一致')]
                e['review_notes'] += ' 全4页未明示新增无限售股份上市日，不能以记入日代替；初扣0有直接暂不扣缴条款，最终税率及送股税基仍未知。'
            if i in [114,188]:
                e['review_notes'] += ' 补税金额保留公告精度；除以现金会得到非标准近似率，本阶段未冻结适用法源，不认证最终税率。'
        # Reuse earlier financial certifications without inventing any new ratio.
        if i in [124,202]:
            e['allocation_rounding_evidence'] = [whole(p['page']) for p in doc['pages'] if '尾数' in p['text'] or (i == 124 and p['page'] == 2)]
        if i == 202:
            other = docs['1202657915']
            e.setdefault('source_conflicts', []).append(dict(kind='SUPPLEMENT_PRINTED_YEAR_CONFLICT_NOT_PIT_CLOCK',
                values=['2016','2015'], resolved=False,
                evidence=[evidence(other,p,other['pages'][p-1]['text']) for p in [1,3]]))
            e['excluded_roles'].append(dict(role='ASSET_PURCHASE_ISSUANCE_NOT_ACCOUNT_EXECUTION',value='36.21/12.07',
                evidence=[evidence(other,2,other['pages'][1]['text'])]))
        e.update(implementation_source_id=doc['announcement_id'], documents=deepcopy(original['documents']),
            reading_sheets=[s for s in sheets if s['index']==i], visual_reviewed=True,
            all_associated_documents_reviewed=all(d['source_available'] for d in docs.values()),
            unavailable_source_ids=[d['announcement_id'] for d in docs.values() if not d['source_available']],
            issuer_terms_complete=i in [69,113], primary_terms_reviewed=i in [69,113],
            prior_source_review=target['source_review'], prior_source_review_sha256=sha(ROOT/target['source_review']),
            approval_scope='Issuer clauses only; no actual account, PIT timing, tax deduction or strategy certification',
            actual_account_allocation_verified=False, actual_tax_payment_verified=False, books_posted=False,
            new_pnl_computed=False, full_strategy_replay_qualified=False)
        events.append(e)
    result = dict(phase='v33-targeted-source-gap-repair', registration_commit=REGISTRATION,
        reviewed_at=datetime.now(timezone.utc).isoformat(), reviewer='Codex completed full-page visual and text review; not external review',
        visual_pack_sha256=sha(PUB/'visual_pack.json'), reading_sheets_sha256=sha(PUB/'reading_sheets.json'),
        events=events, associated_document_records=15, readable_pdfs_reviewed=14, readable_pages_reviewed=47,
        reading_sheets_reviewed=16, unreadable_documents=1, all_associated_documents_reviewed=False,
        network_requests=0, new_pnl_computed=False, qualified_win_rate=None, status='PAPER_ONLY_BLOCKED')
    write_new(PUB/'source_review.json', result)
    print(dict(events=len(events), issuer_complete=sum(e['issuer_terms_complete'] for e in events)))


if __name__ == '__main__':
    record()
