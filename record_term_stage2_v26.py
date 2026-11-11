"""Record the fixed twenty-event full-page review; issuer facts never post accounts."""
from datetime import datetime, timezone
from decimal import Decimal
import json

from prepare_term_stage2_v26 import ROOT, PUB, checked_spec, sha
from record_term_review_v26 import evidence, field


# Values and clauses transcribed from all complete primary/supplementary pages.
# None means no explicit applicable clause certified, never a numerical zero.
CLAUSES = [
    (1, '每股派发现金红利0.0423元（含税）', 1, '0.0423'),
    (1, '每股派发现金红利0.17元（含税）', 1, '0.17'),
    (2, '每股派发现金红利0.13元（含税）', 1, '0.13'),
    (1, '每股派发现金红利0.23元（含税）', 1, '0.23'),
    (2, '每10股派发现金红利2.5元（含税）', 10, '2.5'),
    (1, '每股派发现金红利0.15元（含税）', 1, '0.15'),
    (1, '每股派发现金红利0.18168元（含税）', 1, '0.18168'),
    (1, '每股派发现金红利0.1元（含税）', 1, '0.1'),
    (1, '每股派发现金红利0.30元（含税）', 1, '0.30'),
    (2, '每10股派发现金红利0.70元（含税）', 10, '0.70'),
    (2, '每10股派发现金红利1元（含税）', 10, '1'),
    (2, '每股派发现金红利人民币0.051元（含税）', 1, '0.051'),
    (2, '每10股派发现金红利0.7元（含税）', 10, '0.7'),
    (1, '每股派发现金红利0.50元（含税）', 1, '0.50'),
    (1, '每股派发现金红利0.4元（含税）', 1, '0.4'),
    (1, '每股派发现金红利0.37元（含税）', 1, '0.37'),
    (1, '每股派发现金红利0.5元（含税）', 1, '0.5'),
    (1, '向全体股东按每10股派送现金1元（含税）', 10, '1'),
    (1, '向全体股东每股派发现金红利0.135元（含税）', 1, '0.135'),
    (1, '向全体股东每10股派发现金红利1.50元（含税）', 10, '1.50'),
]
SHARES = {
    6: ('bonus_per_share', 1, '0.18168元（含税），每股派送红股0.4股', 1, '0.4'),
    7: ('bonus_per_share', 1, '0.1元（含税），每股派送红股0.2股', 1, '0.2'),
    9: ('transfer_per_share', 2, '用资本公积金每10股转增1股', 10, '1'),
    10: ('transfer_per_share', 2, '本次不实施公积金转增股本方案', 1, '0'),
    16: ('transfer_per_share', 1, '以资本公积金向全体股东每股转增0.4股', 1, '0.4'),
    17: ('bonus_per_share', 1, '向全体股东按每10股派送现金1元（含税），每10股送红股2股', 10, '2'),
    18: ('bonus_per_share', 1, '0.135元（含税），每股派送红股0.2股', 1, '0.2'),
}
TAX_PAGES = [[2], [2], [2, 3], [2], [2], [2], [2, 3], [2, 3], [2], [2, 3],
             [2], [2, 3], [2], [2, 3], [2], [2], [2, 3], [2], [2, 3], [1, 2]]
NOTES = {
    0: '模板条件句“派送红股或转增股本的”不证明本次送转，也不证明零值。',
    2: 'A股个人最终净额0.104／0.117／0.13与初派0.13分开；H股港股通20%固定扣税不混用。',
    4: '旧税制先扣5%；除息2013-08-22，现金发放08-28，初派0.2375非最终净额。',
    6: '送红股0.4与资本转增分开；QFII／限售股净额0.12351不能补境内无限售个人送股税基。上市不代精确记入。',
    7: '现金0.1、送红股0.2、转增0.4分开；明确股本溢价转增不扣税。QFII现金税0.01及送股税0.02不能替代适用个人送股税基。',
    9: '每10股现金0.70、转增1股；碎股按尾数排序、同尾数电脑抽签，账户真实碎股未证。',
    10: '本次明确不实施公积金转增；股本未变不替代明确不送红股条款，送股仍未知。',
    11: '个人税率按全额／50%计税基数乘统一20%推导，非原文直接10%最终税率；H股另公告。',
    12: '原文仅给25%乘20%的初扣与超过一年税务；短中期最终档位只引用政策未展开，不据常识补齐。',
    17: '旧5%初扣后实际现金0.085，不能用现金0.1乘95%替代混合送股扣税；送股税基与转增税务仍未知。股本表原印数字不一致，不擅改或作账户分配证据。',
    18: '1203246759是股东分立协议转让进展，53.24元为协议价格，非分红；实施来源为1203546059。精确记入、个人送股税基、转增零值未知。',
    19: '旧5%初扣后0.1425；限售／QFII／沪股通0.135不混为无限售个人初派。',
}


def record():
    checked_spec()
    pack = json.loads((PUB/'visual_pack.json').read_text())
    sheets = json.loads((PUB/'reading_sheets.json').read_text())
    events = []
    for original in pack:
        e = {k: original[k] for k in ['index', 'symbol', 'record_date', 'ex_date', 'source_id']}
        i = e['index']
        doc = next(d for d in original['documents'] if d['source_role'] == 'IMPLEMENTATION')
        e['implementation_source_id'] = doc['announcement_id']
        q = lambda page, text: evidence(doc, page, text)
        page, literal, unit, amount = CLAUSES[i]
        fields = {k: field(None, []) for k in ['gross_cash_per_share', 'bonus_per_share', 'transfer_per_share',
                  'cash_pay_date_announced', 'share_credit_date_announced', 'first_trading_date_announced']}
        fields['gross_cash_per_share'] = field(str(Decimal(amount)/unit), [q(page, literal)], 'EXPLICIT_PER_UNIT', unit, amount)
        if i in SHARES:
            key, page, literal, unit, amount = SHARES[i]
            fields[key] = field(str(Decimal(amount)/unit), [q(page, literal)],
                                'EXPLICIT_NEGATIVE' if amount == '0' else 'EXPLICIT_PER_UNIT', unit, amount)
        if i in [7, 17]:
            unit, amount, page, literal = ((1, '0.4', 2, '金向全体股东每股转增0.4股') if i == 7 else
                                          (10, '1', 1, '向全体股东按每10股派送现金1元（含税），每10股送红股2股，每10股资本公积转增1股'))
            fields['transfer_per_share'] = field(str(Decimal(amount)/unit), [q(page, literal)], 'EXPLICIT_PER_UNIT', unit, amount)
            if i == 7:
                fields['transfer_per_share']['method'] = 'CROSS_PAGE_EXPLICIT_PER_UNIT'
                fields['transfer_per_share']['evidence'] = [q(1, '以资本公积'), q(2, '金向全体股东每股转增0.4股')]
        # Tables retain cell boundaries in their exact raw quote; older prose clocks stay separate.
        table_page = {0: 1, 1: 1, 2: 2, 3: 1, 5: 1, 6: 2, 7: 2, 8: 1, 11: 2,
                      13: 2, 14: 1, 15: 1, 16: 2, 18: 2}.get(i)
        if table_page:
            text = doc['pages'][table_page-1]['text']
            a = text.index('股份类别'); b = text.index('\n', text.index('Ａ股', a))
            a = text.rfind('\n', 0, a-1)+1  # Include the heading to disambiguate duplicate tables.
            tq = [q(table_page, text[a:b])]
            fields['cash_pay_date_announced'] = field(e['ex_date'], tq)
            listing = {6: '2022-06-27', 7: '2018-05-18', 16: '2018-05-31', 18: '2017-06-01'}.get(i)
            if listing:
                fields['first_trading_date_announced'] = field(listing, tq)
        else:
            page, date_literal, value = {
                4: (3, '现金红利发放日：2013年8月28日', '2013-08-28'),
                9: (2, '现金红利发放日：2013年6月13日', '2013-06-13'),
                10: (3, '现金红利发放日2013年6月28日', '2013-06-28'),
                12: (2, '现金红利发放日：2014年6月16日', '2014-06-16'),
                17: (2, '现金红利发放日:2015年6月15日', '2015-06-15'),
                19: (2, '现金红利发放日：2015年6月10日', '2015-06-10'),
            }[i]
            fields['cash_pay_date_announced'] = field(value, [q(page, date_literal)])
            if i in [9, 17]:
                literal, value = (('新增可流通股份上市日：2013年6月6日', '2013-06-06') if i == 9 else
                                  ('新增无限售条件流通股份上市日:2015年6月16日', '2015-06-16'))
                fields['first_trading_date_announced'] = field(value, [q(2, literal)])
        old = i in [4, 9, 10, 12, 17, 19]
        tax = dict(investor_scope='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market',
                   initial_withholding_rate='0.05' if old else '0',
                   initial_withholding_basis='DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if i == 12 else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
                   final_rates=None if i == 12 else dict(one_month_inclusive='0.2', over_one_month_through_one_year_inclusive='0.1', over_one_year='0.05' if old else '0'),
                   final_rates_basis='UNKNOWN_SHORT_MEDIUM_BANDS' if i == 12 else 'DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if i == 11 else 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES',
                   partial_final_rates={'over_one_year': '0.05'} if i == 12 else {},
                   initial_net_cash_per_share_announced={4: '0.2375', 9: '0.0665', 10: '0.095', 12: '0.0665', 17: '0.085', 19: '0.1425'}.get(i),
                   final_net_cash_per_share_announced={'one_month_inclusive': '0.104', 'over_one_month_through_one_year_inclusive': '0.117', 'over_one_year': '0.13'} if i == 2 else None,
                   supplement_per_share_announced=None, supplement_per_share_derived=None,
                   bonus_tax_basis_per_share=None, capital_transfer_tax_status='UNKNOWN',
                   account_tax_deduction_verified=False, evidence=[q(n, doc['pages'][n-1]['text']) for n in TAX_PAGES[i]],
                   capital_transfer_tax_evidence=[])
        if i == 7:
            tax['capital_transfer_tax_status'] = 'NO_TAX_EXPLICIT_ISSUER_STATEMENT'
            tax['capital_transfer_tax_evidence'] = [q(3, '本次转增股本的资本公积金来源为股本溢价发行形成的资本公积金，根据现'),
                                                     q(4, '行税收政策，本次资本公积金转增股本不扣税')]
        rounding = [q(3, '每位股东按照分配比例计算后不足一股的部分，按小数点后尾数大小排序向股东依次送一股，直至实际分配股份总数与本次分配股份总数一致，如果尾数相同者多于余股数，则由电脑抽签派送')] if i == 9 else []
        exclusions = []
        if i == 18:
            extra = next(d for d in original['documents'] if d['announcement_id'] == '1203246759')
            exclusions = [dict(announcement_id=extra['announcement_id'], role='SHAREHOLDER_TRANSFER_NOT_DISTRIBUTION',
                               value='53.24', evidence=[evidence(extra, 3, '即53.24元/股')])]
        conflicts = []
        if i == 17:
            conflicts = [dict(kind='ISSUER_TABLE_ARITHMETIC_INCONSISTENCY_NOT_CORRECTED',
                              evidence=[q(3, '二、无限售条件的流通股份1,496,243,31229,921,996149,624,331448,872,9941,945,116,306')],
                              original_bonus_count='29921996', allocation_from_table_allowed=False)]
        e.update(fields=fields, tax_terms=tax, excluded_roles=exclusions, source_conflicts=conflicts,
                 allocation_rounding_evidence=rounding, review_notes=NOTES.get(i, '含税现金、公告支付和适用个人税档分开；未明示送股／转增零值，保留未知。'),
                 documents=original['documents'], reading_sheets=[s for s in sheets if s['index'] == i], visual_reviewed=True,
                 issuer_terms_complete=False, primary_terms_reviewed=False,
                 approval_scope='Issuer source fields only; incomplete event, no account certification',
                 actual_account_allocation_verified=False, actual_tax_payment_verified=False, books_posted=False,
                 new_pnl_computed=False, full_strategy_replay_qualified=False)
        events.append(e)
    result = dict(phase='v26-stage2-fixed-first20', reviewed_at=datetime.now(timezone.utc).isoformat(),
                  reviewer='Codex full-page visual review, not external approval', registration_commit='9c6e4ec',
                  visual_pack_sha256=sha(PUB/'visual_pack.json'), reading_sheets_sha256=sha(PUB/'reading_sheets.json'),
                  full216_review_complete=False, events=events, network_requests=0, qualified_win_rate=None, status='PAPER_ONLY_BLOCKED')
    target = PUB/'source_review.json'
    if target.exists():
        raise ValueError('Do not overwrite source review')
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(dict(events=len(events), ratios=sum(f['value'] is not None for e in events for k, f in e['fields'].items() if k.endswith('_per_share')),
               clocks=sum(f['value'] is not None for e in events for k, f in e['fields'].items() if k.endswith('_announced')), issuer_complete=0))


if __name__ == '__main__':
    record()
