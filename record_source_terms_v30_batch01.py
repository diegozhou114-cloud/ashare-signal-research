"""Transcribe the complete 74-page batch01 review; no portfolio or model writes."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import re

from prepare_source_terms_v30 import ROOT, REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm


# Each tuple is a visually read literal, not a fitted or vendor-filled amount.
CASH = {
    20: (1, '每股派发现金红利0.35元（含税）', 1, '0.35'),
    22: (2, '每股派发现金股利0.15元（含税）', 1, '0.15'),
    24: (2, '每10股派发现金红利人民币7.70元（含税）', 10, '7.70'),
    25: (1, '每股派发现金红利0.25元（含税）', 1, '0.25'),
    26: (2, '每10股派发现金红利4.5元（含税）', 10, '4.5'),
    27: (1, '每股派发现金红利0.008元（含税）', 1, '0.008'),
    28: (1, '扣税前每股现金红利为0.80元', 1, '0.80'),
    29: (2, '每股派发现金红利0.60元（含税）', 1, '0.60'),
    30: (2, '每10股派发现金股利1.16元(含税)', 10, '1.16'),
    31: (1, '每10股派发现金红利2元（含税）', 10, '2'),
    32: (1, '每股派发现金红利0.10991元（含税）', 1, '0.10991'),
    33: (1, '每股派发现金红利0.097元（含税）', 1, '0.097'),
    34: (1, '每股派发现金红利1.60元（含税）', 1, '1.60'),
    35: (1, '每股派发现金红利0.2元（含税）', 1, '0.2'),
    36: (1, '每股派发现金红利6.787元人民币（含税）', 1, '6.787'),
    38: (2, '每10股派发现金股利0.80元（含税）', 10, '0.80'),
    39: (2, '每10股派发现金红利1.00元（含税）', 10, '1.00'),
    40: (1, '每股派发现金红利1.2元（含税）', 1, '1.2'),
    41: (2, '每10股派发现金红利2.00元（含税）', 10, '2.00'),
    42: (2, '每10股派发现金红利1.20元（含税）', 10, '1.20'),
}
TABLE_PAGES = {20: 2, 24: 2, 25: 1, 27: 2, 29: 2, 32: 1, 33: 1, 34: 1, 35: 1, 36: 1, 40: 2}
PAY = {20: '2018-06-13', 22: '2013-10-15', 24: '2021-05-31', 25: '2018-06-08',
       26: '2013-07-17', 27: '2023-08-10', 28: '2013-06-07', 29: '2019-06-27',
       30: '2015-05-26', 31: '2015-06-05', 32: '2023-07-07', 33: '2026-07-10',
       34: '2018-04-04', 35: '2017-05-12', 36: '2017-07-07', 38: '2014-05-27',
       39: '2016-07-22', 40: '2018-05-31', 41: '2016-08-12', 42: '2013-07-30'}
TAX_PAGES = {20: [2, 3], 22: [2], 24: [3], 25: [2], 26: [2], 27: [2, 3],
             28: [1, 2], 29: [3], 30: [2], 31: [1, 2], 32: [2], 33: [2, 3],
             34: [2], 35: [2], 36: [2], 38: [2], 39: [2], 40: [2], 41: [2], 42: [2]}
INITIAL_NET = {20: '0.35', 22: '0.1175', 24: None, 25: '0.25', 26: '0.4275',
               27: '0.008', 28: '0.76', 29: '0.60', 30: '0.1102', 31: '0.19',
               32: '0.10991', 33: '0.097', 34: '1.60', 35: '0.20', 36: '6.787',
               38: '0.076', 39: '0.10', 40: '1.20', 41: '0.20', 42: '0.114'}
LEGACY = {22, 26, 28, 30, 31, 38, 42}
NOTES = {
    20: '税档跨2/3页；模板未明确送转零值。',
    22: '送红股每10股5股；5%初扣后现金0.1175含混合送股影响，不用0.15乘95%替代。送股税基、转增、精确记入日未知。补充公告是非公开发行价/数量调整，其回顾预案不转增不替代本次实施的明确零条款。',
    24: '明确本次仅现金、无送股和转增；每10股实际7.70元与0.7682除权参考量分开。税务暂不代扣；未在适用个人段明列初派净现金金额，不将算术值写成公告直接载额。条款齐备只限发行人，不证明到账。',
    25: '模板条件句不证明本次送转或明确零值。',
    26: '2013年5%初扣与最终20%/10%/5%分开；除息7月11日不是7月17日支付日。',
    27: '0.008与QFII净额0.0072分开；税档跨2/3页。',
    28: '0.80来自明确扣税前每股现金标题；32.13%是每股分配比例提示，不是送股。税务适用个人段跨1/2页。',
    29: '初派0.60与其他投资者0.54分开。',
    30: '每10股现金1.16；先派0.1102不是QFII/沪股通0.1044。',
    31: '首页0.19/0.18/0.16未逐一指定主体和税龄，不全部当境内个人最终净额；适用段明确先派0.19及最终20%/10%/5%。',
    32: '无限售个人先派0.10991；限售段原印10%计入与净额0.09892有异常，原文保留不修正，不套到无限售个人。总派额原精度103,381,995.56810保留。',
    33: '先派0.097；按税龄最终0.0776/0.0873/0.097为公告载额，跨2/3页，不能用最终净额替换初派。',
    34: '税率表0.32/0.16为本次对应税款，不是每股红利；个人初派1.60。',
    35: '实施0.2；补充文件25.10改24.90及发行数量是资产购买/融资调整，不是散户分配或到账。',
    36: '6.787元人民币含税；税龄20%/10%/0；其他投资者6.1083不作个人初派。',
    38: '资本公积每10股转增10股；5月22日上市与5月27日现金分开。泛称直接记入未写日期；不以上市代记入，不由资本公积名称推免税。',
    39: '明确本年度不进行资本公积转增，未明确不送红股，不能两项均补零。',
    40: '初派1.20；模板派送红股或转增条件句不证明零值。',
    41: '每10股2.00，个人先派0.20；补充文件5.21改5.01及发行数量属重组/融资，不是账户分配或到账。',
    42: '明确不进行资本公积金转增，送股未知；初扣由25%计入乘20%税率得5%，不是原文直写5%；最终20%/10%/5%与初派0.114分开。',
}


def date_quotes(index, doc):
    q = lambda p, s: evidence(doc, p, s)
    if index in TABLE_PAGES:
        page = TABLE_PAGES[index]
        text = norm(doc['pages'][page-1]['text'])
        if index == 33:
            # Use the complete first table on page1, avoiding a header split at page end.
            literal = re.search(r'相关日期股份类别股权登记日.*?A股\d{4}/\d+/\d+[-－]\d{4}/\d+/\d+\d{4}/\d+/\d+', text).group()
        else:
            literal = re.search(r'三、相关日期股份类别股权登记日.*?A股\d{4}/\d+/\d+[-－]\d{4}/\d+/\d+\d{4}/\d+/\d+', text).group()
        return [q(page, literal)]
    pages = {22: 2, 26: 3, 28: 2, 30: 3, 31: 2, 38: 3, 39: 3, 41: 3, 42: 2}
    page = pages[index]; text = norm(doc['pages'][page-1]['text'])
    literal = re.search(r'现金红利发放日(?:现金红利发放日)?[:：]?(\d{4}年\d+月\d+日)', text).group()
    return [q(page, literal)]


def record():
    spec = checked_spec(); batch, pub, _ = batch_scope(spec, 'batch01')
    pack = json.loads((pub/'visual_pack.json').read_text())
    sheets = json.loads((pub/'reading_sheets.json').read_text()); result = []
    assert list(CASH) == batch['event_indices'] == [e['index'] for e in pack]
    for original in pack:
        e = {k: original[k] for k in ['index', 'symbol', 'record_date', 'ex_date', 'source_id']}; i = e['index']
        doc = next(d for d in original['documents'] if d['announcement_id'] == e['source_id'])
        q = lambda p, s: evidence(doc, p, s)
        page, literal, unit, amount = CASH[i]
        fields = {k: field(None, []) for k in ['gross_cash_per_share', 'bonus_per_share', 'transfer_per_share', 'cash_pay_date_announced', 'share_credit_date_announced', 'first_trading_date_announced']}
        fields['gross_cash_per_share'] = field(str(Decimal(amount)/unit), [q(page, literal)], 'EXPLICIT_PRETAX_CASH_HEADING' if i == 28 else 'EXPLICIT_PER_UNIT', unit, amount)
        fields['cash_pay_date_announced'] = field(PAY[i], date_quotes(i, doc))
        if i == 22:
            fields['bonus_per_share'] = field('0.5', [q(2, '每10股送红股5股(含税)')], 'EXPLICIT_PER_UNIT', 10, '5')
            fields['first_trading_date_announced'] = field('2013-10-11', [q(2, '新增无限售条件流通股份上市日：2013年10月11日')])
        if i == 24:
            zeros = [q(2, '公司本次仅进行现金红利分配，无送股和转增分配')]
            for k in ['bonus_per_share', 'transfer_per_share']:
                fields[k] = field('0', zeros, 'EXPLICIT_NEGATIVE', 1, '0')
            for k in ['share_credit_date_announced', 'first_trading_date_announced']:
                fields[k] = dict(value=None, status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES', evidence=zeros, reason='Explicitly no bonus or capital transfer shares in this implementation')
        if i == 38:
            fields['transfer_per_share'] = field('1', [q(2, '向全体股东进行资本公积金转增股本，每10股转增10股')], 'EXPLICIT_PER_UNIT', 10, '10')
            fields['first_trading_date_announced'] = field('2014-05-22', [q(3, '新增无限售条件流通股份上市日：2014年5月22日')])
        if i in [39, 42]:
            clause = '本年度公司不进行资本公积金转增股本' if i == 39 else '不进行资本公积金转增股本'
            fields['transfer_per_share'] = field('0', [q(2, clause)], 'EXPLICIT_NEGATIVE', 1, '0')
        tax = dict(investor_scope='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market',
                   initial_withholding_rate='0.05' if i in LEGACY else '0',
                   initial_withholding_basis='DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if i == 42 else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
                   final_rates=dict(one_month_inclusive='0.2', over_one_month_through_one_year_inclusive='0.1', over_one_year='0.05' if i in LEGACY else '0'),
                   final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES' if i != 34 else 'EXPLICIT_ANNOUNCED_TAX_TABLE',
                   initial_net_cash_per_share_announced=INITIAL_NET[i], final_net_cash_per_share_announced=None,
                   supplement_per_share_announced=None, supplement_per_share_derived=None, bonus_tax_basis_per_share=None,
                   capital_transfer_tax_status='UNKNOWN', capital_transfer_tax_evidence=[], account_tax_deduction_verified=False,
                   evidence=[q(n, doc['pages'][n-1]['text']) for n in TAX_PAGES[i]])
        if i == 33:
            tax['final_net_cash_per_share_announced'] = dict(one_month_inclusive='0.0776', over_one_month_through_one_year_inclusive='0.0873', over_one_year='0.097')
        excluded = []; conflicts = []
        if i in [22, 35, 41]:
            ident, page, clause, value = {
                22: ('63153927', 2, '本次非公开发行股票的发行价格由不低于32.06元/股调整为不低于21.27元/股', '21.27'),
                35: ('1203515714', 2, '发行价格由原25.10元/股调整为24.90元/股', '24.90'),
                41: ('1202562273', 2, '发行价格由原5.21元/股调整为5.01元/股', '5.01'),
            }[i]
            other = next(d for d in original['documents'] if d['announcement_id'] == ident)
            excluded.append(dict(role='ASSET_OR_FINANCING_ISSUE_PRICE_NOT_DISTRIBUTION', value=value, evidence=[evidence(other, page, clause)]))
        if i == 24:
            excluded.append(dict(role='VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND', value='0.7682', evidence=[q(2, '每股现金红利=参与分配的股本总数×实际分派的每股现金红利÷总股本=7,022,339,968×0.77÷7,039,099,786≈0.7682元/股')]))
        if i == 28:
            excluded.append(dict(role='DISTRIBUTION_RATIO_NOT_BONUS_SHARES', value='32.13%', evidence=[q(1, '每股分配比例为32.13%')]))
        if i == 31:
            excluded.append(dict(role='UNASSIGNED_HEADLINE_NET_AMOUNTS_NOT_FINAL_PERSONAL_SCHEDULE', value='0.19/0.18/0.16', evidence=[q(1, '根据持股主体和持股期限的不同，分别为0.19元、0.18元、0.16元')]))
        if i == 32:
            conflicts.append(dict(kind='RESTRICTED_SHARE_TAX_WORDING_NOT_CORRECTED', original_inclusion='10%', original_net='0.09892', applicable_to_unrestricted_personal_tax=False,
                                  evidence=[q(3, '解禁前取得的股息红利暂减按10%计入应纳税所得额，税后实际派发现金红利为每股人民币0.09892元')]))
        if i == 34:
            excluded.append(dict(role='TAX_LIABILITY_NOT_CASH_DIVIDEND', value='0.32/0.16', evidence=[q(2, '具体税率详见下表：持股期限股息红利所得计入应纳税所得额情况实际税负公司本次股息红利对应税款（元）1个月以内（含1个月）全额计入20%0.321个月以上至1年（含1年）50%计入10%0.16')]))
        e.update(fields=fields, implementation_source_id=doc['announcement_id'], documents=original['documents'],
                 tax_terms=tax, excluded_roles=excluded, source_conflicts=conflicts, allocation_rounding_evidence=[],
                 reading_sheets=[s for s in sheets if s['index'] == i], visual_reviewed=True, review_notes=NOTES[i],
                 issuer_terms_complete=(i == 24), primary_terms_reviewed=(i == 24),
                 approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
                 actual_account_allocation_verified=False, actual_tax_payment_verified=False, books_posted=False,
                 new_pnl_computed=False, full_strategy_replay_qualified=False)
        result.append(e)
    output = dict(phase='v30-batch01', registration_commit=REGISTRATION, reviewed_at=datetime.now(timezone.utc).isoformat(),
                  reviewer='Codex full-page visual and text review; same-agent independent code path to follow',
                  visual_pack_sha256=sha(pub/'visual_pack.json'), reading_sheets_sha256=sha(pub/'reading_sheets.json'),
                  events=result, network_requests=0, full178_review_complete=False, full216_review_complete=False,
                  new_pnl_computed=False, qualified_win_rate=None, status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json', output)
    print(dict(events=len(result), issuer_complete=sum(e['issuer_terms_complete'] for e in result)))


if __name__ == '__main__':
    record()
