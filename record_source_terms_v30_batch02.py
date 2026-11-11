"""Transcribe the fixed second batch after reading all 69 pages and 22 sheets."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import re

from prepare_source_terms_v30 import REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm

CASH = {
    43: (1, '每10股派发现金红利1.2元（含税）', 10, '1.2'),
    44: (1, '每股派发现金红利0.3元（含税）', 1, '0.3'),
    45: (1, '每股派发现金红利0.11元（含税）', 1, '0.11'),
    46: (1, '每股派发现金红利0.42元（含税）', 1, '0.42'),
    47: (1, '每股派发现金红利1.00元（含税）', 1, '1.00'),
    48: (1, '每股派发现金红利1.15元（含税）', 1, '1.15'),
    49: (1, 'A股每股现金红利(税前)0.15元', 1, '0.15'),
    50: (2, '每10股派发现金红利0.6元（含税）', 10, '0.6'),
    52: (2, '每10股派发现金红利3.30元（含税）', 10, '3.30'),
    53: (1, '每10股派发现金红利1.00元（含税）', 10, '1.00'),
    54: (2, '每股派发现金红利1.00元（含税）', 1, '1.00'),
    55: (1, '每股派发现金红利0.5元（含税）', 1, '0.5'),
    56: (2, '每股派发现金红利0.56元（含税）', 1, '0.56'),
    57: (1, '每股派发现金红利0.35元（含税）', 1, '0.35'),
    58: (2, '每股派发现金红利0.10元（含税）', 1, '0.10'),
    59: (1, '每股派发现金红利0.60元（含税）', 1, '0.60'),
    61: (2, '每股派发现金红利0.17元（含税）', 1, '0.17'),
    62: (1, '每股派发现金红利0.025元（含税）', 1, '0.025'),
    63: (1, '每股派发现金红利0.18元（含税）', 1, '0.18'),
    64: (1, '每股派发现金红利1.28元（含税）', 1, '1.28'),
}
PAY = {43:'2014-07-21',44:'2014-04-29',45:'2020-06-24',46:'2023-05-25',
       47:'2017-07-17',48:'2020-08-03',49:'2015-05-12',50:'2015-05-07',
       52:'2013-07-26',53:'2022-07-14',54:'2017-07-10',55:'2025-10-13',
       56:'2018-06-19',57:'2020-06-18',58:'2023-06-28',59:'2018-08-17',
       61:'2025-07-11',62:'2022-07-06',63:'2023-06-30',64:'2019-06-28'}
TABLE_PAGES = {45:1,46:1,47:2,48:2,53:2,54:2,55:1,56:2,57:1,58:2,
               59:1,61:2,62:1,63:2,64:2}
TAX_PAGES = {43:[2],44:[2],45:[2],46:[2],47:[2],48:[2],49:[2,3],50:[2,3],
             52:[2],53:[2],54:[3,4],55:[2,3],56:[2,3],57:[2],58:[3],
             59:[2],61:[2,3],62:[2,3],63:[2],64:[2,3]}
INITIAL_NET = {43:'0.114',44:'0.285',45:'0.110',46:'0.42',47:None,48:'1.15',
               49:'0.1425',50:'0.052',52:'0.3135',53:'0.10',54:'1.00',55:'0.5',
               56:None,57:'0.35',58:'0.10',59:'0.60',61:'0.17',62:'0.025',
               63:'0.18',64:'1.28'}
LEGACY = {43,44,49,50,52}
DERIVED_FINAL = {46,47,53,56}
ZERO_QUOTES = {48:[(2,'2019年度，公司不派送红股或转增股本')],
               53:[(1,'公司本次仅进行现金红利分配，'),(2,'无送股和转增股份')],
               58:[(2,'本次利润分配方案仅进行现金红利分配，不涉及送转股或转增')]}
NOTES = {
    43:'每10股转增10股承接同句单位；上市7月22日，现金7月21日，未认证记入日期、送股零值或资本免税。',
    44:'公告原载4月22日收市后直接记入，保留早于除权4月23日的文字并标记待核。上市4月24日、派息4月29日。仅明载初扣5%，最终税档未展开，不按政策常识填入。',
    45:'初派原精度0.110保留；QFII与香港结算0.099不是个人初派。模板不证明送转零值。',
    46:'最终短中档由全额/50%计入乘统一20%推导，长档免税；不是公告直接写出的有效税率。',
    47:'A股1.00人民币/7月17日与B股0.147119美元/7月28日分开。A个人段没有初派字面金额，不用居民机构金额填入。税档由计入比例乘20%推导。',
    48:'明确不派送红股或转增，发行人条款齐备；A个人先派1.15。B股0.162262美元/8月14日不进入A股字段。',
    49:'A股税前标题0.15认证，正文每10股1.50跨页不误读页码2为210股。A个人先派0.1425，B个人0.023232美元不混用；A股支付5月12日而B股5月28日。',
    50:'每10股现金0.6、送1、资本转增15分列。初扣5%下公告个人初派0.052，不用现金乘95%的0.057替换；送股税基与资本税务仍未知。',
    52:'除息7月22日，支付7月26日；每10股3.30和每股初派0.3135分开。',
    53:'跨页完整否定证实无送股和转增；实际每股0.10与虚拟参考0.0992分开。最终税档由计入比例乘20%推导，限售段0.09不作无限售个人初派。',
    54:'个人税档跨3/4页；先派1.00。条件模板不能证明本次送转零值。',
    55:'2025半年每股0.5；表内0.1/0.05为税款不是红利。正文按先进先出明确每股补税0.1/0.05与长免，不除以10，不代表券商已扣。',
    56:'A股0.56人民币/6月19日与B股0.087552美元/6月29日分开。A个人没有初派字面金额，机构0.56不补入。税档由全额/50%乘20%推导。',
    57:'个人初派0.35与QFII/沪股通0.315分开；送转零值未知。',
    58:'实际每股0.10与虚拟参考0.098分开；明确仅现金、不涉及送转股或转增，发行人条款齐备。',
    59:'个人初派0.60；QFII/沪股通0.54不混用。',
    61:'此公告仅适用A股；H股另行派发。A个人初派0.17，0.153是其他主体净额。',
    62:'初派0.025，最终按税龄0.02/0.0225/0.025均为公告载额；不能用最终净额替换初派。',
    63:'个人初派0.18；原载长档暂免征收个人所得额措辞保留，不修正文稿。',
    64:'个人初派1.28；最终税档跨2/3页。QFII/沪股通1.152不混用。',
}


def date_quotes(i, doc):
    if i in TABLE_PAGES:
        p = TABLE_PAGES[i]; text = norm(doc['pages'][p-1]['text'])
        pattern = r'股份类别股权登记日.*?现金红利发放日A股\d{4}/\d+/\d+[-－]\d{4}/\d+/\d+\d{4}/\d+/\d+'
        matches = list(re.finditer(pattern, text)); assert matches
        literal = matches[-1].group()
        if len(matches) > 1:
            literal = '三、相关日期'+literal
        return [evidence(doc, p, literal)]
    p = {43:2,44:2,49:2,50:2,52:3}[i]
    text = norm(doc['pages'][p-1]['text'])
    pattern = (r'A股' if i == 49 else '')+r'现金红利发放日[:：]?(\d{4}年\d+月\d+日)'
    return [evidence(doc, p, re.search(pattern, text).group())]


def record():
    spec = checked_spec(); batch, pub, _ = batch_scope(spec, 'batch02')
    pack = json.loads((pub/'visual_pack.json').read_text())
    sheets = json.loads((pub/'reading_sheets.json').read_text()); events = []
    assert list(CASH) == batch['event_indices'] == [e['index'] for e in pack]
    for original in pack:
        e = {k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']}; i = e['index']
        doc = next(d for d in original['documents'] if d['announcement_id'] == e['source_id'])
        q = lambda p,s:evidence(doc,p,s)
        fields = {k:field(None,[]) for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']}
        p,literal,unit,amount = CASH[i]
        fields['gross_cash_per_share'] = field(str(Decimal(amount)/unit),[q(p,literal)],'EXPLICIT_A_SHARE_PRETAX_HEADING' if i == 49 else 'EXPLICIT_PER_UNIT',unit,amount)
        fields['cash_pay_date_announced'] = field(PAY[i],date_quotes(i,doc))
        if i in ZERO_QUOTES:
            zeros = [q(p,s) for p,s in ZERO_QUOTES[i]]
            for k in ['bonus_per_share','transfer_per_share']:
                fields[k] = field('0',zeros,'EXPLICIT_NEGATIVE',1,'0')
            for k in ['share_credit_date_announced','first_trading_date_announced']:
                fields[k] = dict(value=None,status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',evidence=zeros,reason='Explicitly no bonus or capital transfer shares')
        if i == 43:
            fields['transfer_per_share'] = field('1',[q(1,'向全体股东每10股派发现金红利1.2元（含税），转增10股')],'EXPLICIT_SHARED_PER_TEN_UNIT',10,'10')
            fields['first_trading_date_announced'] = field('2014-07-22',[q(2,'新增无限售条件流通股份上市流通日2014年7月22日')])
        if i == 44:
            fields['transfer_per_share'] = field('0.2',[q(2,'资本公积金转增股本方案：公司以总股本971,174,633股为基数，拟向全体股东每10股转增2股')],'EXPLICIT_PER_UNIT',10,'2')
            fields['first_trading_date_announced'] = field('2014-04-24',[q(2,'新增股份可上市流通日：2014年4月24日')])
            fields['share_credit_date_announced'] = field('2014-04-22',[q(3,'公司所分派股份于2014年4月22日上海证券交易所收市后直接计入公司股东账户')])
        if i == 50:
            fields['bonus_per_share'] = field('0.1',[q(2,'向全体股东每10股送红股1股')],'EXPLICIT_PER_UNIT',10,'1')
            fields['transfer_per_share'] = field('1.5',[q(2,'以资本公积金向全体股东每10股转增15股')],'EXPLICIT_PER_UNIT',10,'15')
            fields['first_trading_date_announced'] = field('2015-05-08',[q(2,'新增无限售条件流通股份上市日：2015年5月8日')])
        tax = dict(investor_scope='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market',
            initial_withholding_rate='0.05' if i in LEGACY else '0',
            initial_withholding_basis='EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
            final_rates=None if i == 44 else dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0.05' if i in LEGACY else '0'),
            final_rates_basis='UNKNOWN' if i == 44 else 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if i in DERIVED_FINAL else 'EXPLICIT_ANNOUNCED_TAX_TABLE' if i == 55 else 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES',
            initial_net_cash_per_share_announced=INITIAL_NET[i],
            initial_net_cash_evidence=[q(1,'每股派发现金红利（扣税后）：个人股东和证券投资基金股东红利为人民币0.052元')] if i == 50 else [],
            final_net_cash_per_share_announced=dict(one_month_inclusive='0.02',over_one_month_through_one_year_inclusive='0.0225',over_one_year='0.025') if i == 62 else None,
            supplement_per_share_announced=dict(one_month_inclusive='0.1',over_one_month_through_one_year_inclusive='0.05',over_one_year='0') if i == 55 else None,
            supplement_per_share_derived=None,bonus_tax_basis_per_share=None,capital_transfer_tax_status='UNKNOWN',capital_transfer_tax_evidence=[],
            account_tax_deduction_verified=False,evidence=[q(n,doc['pages'][n-1]['text']) for n in TAX_PAGES[i]])
        excluded = []
        if i in [47,48,49,56]:
            value = {47:'0.147119',48:'0.162262',49:'0.024455',56:'0.087552'}[i]
            clause = 'B股每股现金红利'+('(税前)' if i == 49 else '')+value+'美元'
            excluded.append(dict(role='B_SHARE_USD_CASH_NOT_A_SHARE_CNY',value=value,evidence=[q(1,clause)]))
        if i in [53,58]:
            value = '0.0992' if i == 53 else '0.098'
            clause = ('虚拟分派的现金红利=（参与分配的股本总数×实际分派的每股现金红利）÷总股本=4,441,428,794×0.10÷4,479,341,308≈0.0992元/股' if i == 53 else
                      '虚拟分派的每股现金红利=（参与分配的股本总数×实际分派的每股现金红利）÷总股本=（3,127,952,149股×0.10元）÷3,188,722,696股≈0.098元')
            excluded.append(dict(role='VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND',value=value,evidence=[q(2,clause)]))
        if i == 55:
            excluded.append(dict(role='TAX_LIABILITY_NOT_CASH_DIVIDEND',value='0.1/0.05',evidence=[q(2,doc['pages'][1]['text'])]))
        conflicts = [dict(kind='ANNOUNCED_CREDIT_PRECEDES_EX_DATE_NOT_CORRECTED',announced_credit='2014-04-22',account_credit_verified=False,evidence=fields['share_credit_date_announced']['evidence'])] if i == 44 else []
        e.update(fields=fields,implementation_source_id=doc['announcement_id'],documents=original['documents'],
            tax_terms=tax,excluded_roles=excluded,source_conflicts=conflicts,allocation_rounding_evidence=[],
            reading_sheets=[s for s in sheets if s['index'] == i],visual_reviewed=True,review_notes=NOTES[i],
            issuer_terms_complete=i in ZERO_QUOTES,primary_terms_reviewed=i in ZERO_QUOTES,
            approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,
            new_pnl_computed=False,full_strategy_replay_qualified=False)
        events.append(e)
    output = dict(phase='v30-batch02',registration_commit=REGISTRATION,reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Codex full-page visual and text review; same-agent independent code path to follow',
        visual_pack_sha256=sha(pub/'visual_pack.json'),reading_sheets_sha256=sha(pub/'reading_sheets.json'),events=events,
        network_requests=0,full178_review_complete=False,full216_review_complete=False,new_pnl_computed=False,
        qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json',output)
    print(dict(events=len(events),issuer_complete=sum(e['issuer_terms_complete'] for e in events)))


if __name__ == '__main__':
    record()
