"""Transcribe the 20 fixed batch04 events after full text and visual review."""
from datetime import datetime, timezone
from decimal import Decimal
import json

from prepare_source_terms_v30 import REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm

CASH = {88:(1,1,'0.091'),89:(2,1,'0.300'),90:(1,1,'0.3'),91:(1,1,'0.8'),
        92:(1,1,'0.05'),93:(1,1,'0.3'),94:(1,1,'0.26'),95:(1,1,'0.742'),
        96:(2,1,'0.18800'),97:(1,1,'0.085'),98:(1,10,'4.8'),99:(2,10,'2'),
        100:(2,1,'0.52'),101:(1,1,'0.3'),102:(1,1,'0.3'),103:(1,1,'0.5'),
        104:(1,1,'0.04649'),105:(1,1,'0.1'),106:(1,10,'8.0'),107:(1,1,'0.3307')}
TRANSFER = {93:(1,1,'0.4','以资本公积金向全体股东每股转增0.4股'),
            98:(1,10,'4.2','以资本公积转增股本方式向全体股东每10股转增4.2股'),
            99:(2,10,'4','资本公积金每10股转增股本4股'),
            100:(2,1,'0.35','以资本公积金向全体股东每股转增0.35股'),
            103:(1,1,'0.4','以资本公积金向全体股东每股转增0.4股'),
            106:(1,10,'4','以资本公积转增股本方式向全体股东每10股转增4股')}
LISTING = {93:'2022-06-24',98:'2022-07-15',99:'2019-06-20',100:'2022-07-29',103:'2020-07-13',106:'2021-05-20'}
INITIAL = {88:'0.091',89:'0.300',90:'0.3',91:'0.80',92:'0.05',93:'0.3',94:'0.26',95:'0.742',96:'0.18800',
           97:'0.085',98:'0.48',99:'0.2',100:'0.52',101:'0.3',102:'0.30',103:'0.5',104:'0.04649',105:'0.10',106:'0.8',107:'0.3307'}
NOTES = {
    88:'个人初派0.091，暂不扣缴，最终20/10/0；重复日期表引用带章节定位。送转零值未明示。',
    89:'现金及个人初派均保留0.300精度；QFII/沪股通0.270不混。送转零值未明示。',
    90:'个人实际每股派发0.3；QFII0.27不是个人初派。送转零值未明示。',
    91:'税前0.8、个人初派原精度0.80；最终短中档由计入比例乘20%推导，不标直接税率。',
    92:'个人初派0.05，其他主体0.045不混；政策引用原措辞保留，不推送转零值。',
    93:'转增0.4；上市6月24日、派息6月23日分别记。补充减持调整含13,050,699.2原值，不推账户碎股或精确到账。',
    94:'每股0.26、个人初派0.26；本年度未载明确送转零值，不套用其他年度方案。',
    95:'每股0.742；第二份日期表跨页，改引首页完整表；限售0.6678不作个人初派。',
    96:'税前和个人初派保留0.18800；原文“派发的现金红利”不改稿。其他主体0.16920不混。',
    97:'个人初派0.085；原文“暂免征个人所得税”不补“收”；（2）、类别界限保留。',
    98:'实际现金0.48/转增0.42；除权参考0.47821/0.41843另列，不能用于账户分配。上市不是精确到账。',
    99:'以实施公告0.2/0.4为准；提示性公告描述回购基数，非账户凭证。参考0.1999/0.3998另列；资本溢价转增明确不扣税。',
    100:'转债113616停止转股不是股票停牌。实施0.52/0.35，初派0.52；最终按税龄0.416/0.468/0.52分别列。',
    101:'个人初派0.3；原税档“应纳所得税”“含1年的”不修稿；其他主体0.27不混。',
    102:'税前0.3、个人初派原精度0.30；首页完整日期表可核。送转零值未明示。',
    103:'更正前沪港通0.9/重述0.90改为0.45，个人初派仍0.5；税条款引更正后段。保留原公告，未认证更正在信号时已知。资本转增明确不扣税；上市7月13日非到账日。',
    104:'个人初派0.04649，长档原载免征个人所得税；其他主体0.04184不混。无明确送转零值。',
    105:'2026半年税前0.1、个人初派原精度0.10；暂不扣缴所得税不等于最终免税。',
    106:'实际0.8/0.4；参考0.7983/0.3992另列；个人股利0.8与QFII0.72分开。',
    107:'个人初派0.3307，最终税档跨页；其他主体0.29763不混。无明确送转零值。',
}


def all_pages(doc):
    return [evidence(doc,p['page'],p['text']) for p in doc['pages']]


def date_quote(i,doc,e):
    page = 2 if i in TRANSFER or i in [89,96] else 1
    slash = lambda v:'/'.join(str(int(x)) for x in v.split('-'))
    header = '股份类别股权登记日最后交易日除权（息）日'
    if i in LISTING:header += '新增无限售条件流通股份上市日'
    literal = header+'现金红利发放日Ａ股'+slash(e['record_date'])+'－'+slash(e['ex_date'])
    if i in LISTING:literal += slash(LISTING[i])
    literal += slash(e['ex_date'])
    if norm(doc['pages'][page-1]['text']).count(norm(literal)) > 1:literal = '三、相关日期'+literal
    return [evidence(doc,page,literal)]


def record():
    spec=checked_spec();batch,pub,_=batch_scope(spec,'batch04')
    pack=json.loads((pub/'visual_pack.json').read_text());sheets=json.loads((pub/'reading_sheets.json').read_text())
    assert list(CASH)==batch['event_indices']==[e['index'] for e in pack]
    events=[]
    for original in pack:
        e={k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']};i=e['index']
        doc=next(d for d in original['documents'] if d['announcement_id']==e['source_id'])
        q=lambda p,s:evidence(doc,p,s)
        fields={k:field(None,[]) for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']}
        p,u,a=CASH[i];literal='每'+('10' if u==10 else '')+'股派'+('送' if i==99 else '发')+'现金'+('股利' if i==99 else '红利')+a+'元（含税）'
        fields['gross_cash_per_share']=field(str(Decimal(a)/u),[q(p,literal)],'EXPLICIT_PER_UNIT',u,a)
        if i in TRANSFER:
            p,u,a,literal=TRANSFER[i]
            fields['transfer_per_share']=field(str(Decimal(a)/u),[q(p,literal)],'EXPLICIT_PER_UNIT',u,a)
            fields['first_trading_date_announced']=field(LISTING[i],date_quote(i,doc,e))
        fields['cash_pay_date_announced']=field(e['ex_date'],date_quote(i,doc,e))
        taxdoc=next(d for d in original['documents'] if d['announcement_id']=='1208019389') if i==103 else doc
        tq=all_pages(taxdoc)
        if i==103:
            p=taxdoc['pages'][1];tq=[evidence(taxdoc,2,p['text'][p['text'].index('现更正如下'):]),evidence(taxdoc,3,taxdoc['pages'][2]['text'])]
        tax=dict(investor_scope='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market',
            source_id=taxdoc['announcement_id'],initial_withholding_rate='0',initial_withholding_basis='EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
            final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0'),
            final_rates_basis='DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if i==91 else 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES',
            initial_net_cash_per_share_announced=INITIAL[i],initial_net_cash_evidence=[],
            final_net_cash_per_share_announced=dict(one_month_inclusive='0.416',over_one_month_through_one_year_inclusive='0.468',over_one_year='0.52') if i==100 else None,
            supplement_per_share_announced=None,supplement_per_share_derived=None,bonus_tax_basis_per_share=None,
            capital_transfer_tax_status='UNKNOWN',capital_transfer_tax_evidence=[],account_tax_deduction_verified=False,evidence=tq)
        if i in [99,103]:
            literal='本次转增股本的资本公积金来源为股本溢价发行所形成的资本公积金，本次转增股本不扣税' if i==99 else '本次转增股本的资本公积来源为股票溢价发行形成的资本公积，根据现行税收政策，本次资本公积转增股本不扣税'
            tax.update(capital_transfer_tax_status='NO_TAX_EXPLICIT_ISSUER_STATEMENT',capital_transfer_tax_evidence=[evidence(taxdoc,4 if i==99 else 3,literal)])
        excluded=[]
        if i in [98,99,106]:
            excluded.append(dict(role='DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION',value={98:'0.47821/0.41843',99:'0.1999/0.3998',106:'0.7983/0.3992'}[i],evidence=[q(2,doc['pages'][1]['text'])]))
        if i in [93,99,100]:
            other=next(d for d in original['documents'] if d['announcement_id']!=e['source_id'])
            role={93:'INSIDER_SALE_ADJUSTMENT_NOT_ACCOUNT_ALLOCATION',99:'EARLIER_SHARE_BASE_NOTICE_NOT_FINAL_IMPLEMENTATION',100:'CONVERTIBLE_STOP_NOT_STOCK_SUSPENSION'}[i]
            excluded.append(dict(role=role,value={93:'13,050,699.2',99:'101,255,400',100:'113616'}[i],evidence=all_pages(other)))
        corrections=[]
        if i==103:
            corrections.append(dict(kind='HK_CONNECT_NET_CORRECTED_NOT_PERSONAL_INITIAL',original_source_id=doc['announcement_id'],correction_source_id=taxdoc['announcement_id'],
                original_literal='0.9',quoted_original_literal='0.90',corrected_literal='0.45',domestic_person_initial_literal='0.5',
                correction_publication_time_verified=False,applied_to_strategy_signal=False,
                evidence=[q(3,doc['pages'][2]['text'])]+all_pages(taxdoc)))
        e.update(fields=fields,implementation_source_id=doc['announcement_id'],documents=original['documents'],tax_terms=tax,
            excluded_roles=excluded,source_conflicts=[],source_corrections=corrections,allocation_rounding_evidence=[],
            reading_sheets=[s for s in sheets if s['index']==i],visual_reviewed=True,all_associated_documents_reviewed=True,
            review_notes=NOTES[i],issuer_terms_complete=False,primary_terms_reviewed=False,
            approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,new_pnl_computed=False,full_strategy_replay_qualified=False)
        events.append(e)
    output=dict(phase='v30-batch04',registration_commit=REGISTRATION,reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Codex full-page visual and text review; same-agent independent code path to follow',
        visual_pack_sha256=sha(pub/'visual_pack.json'),reading_sheets_sha256=sha(pub/'reading_sheets.json'),events=events,
        associated_documents=24,readable_pdfs_reviewed=24,unreadable_documents=0,all_associated_documents_reviewed=True,
        network_requests=0,full178_review_complete=False,full216_review_complete=False,new_pnl_computed=False,qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json',output);print(dict(events=len(events),issuer_complete=0))


if __name__=='__main__':record()
