"""Transcribe 20 fixed events after reading 77 available pages and 23 sheets."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import re

from prepare_source_terms_v30 import REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm

CASH = {
    65:(1,'每股派发现金红利0.32元（含税）',1,'0.32'),
    66:(2,'每股派发现金股利0.28042元（含税）',1,'0.28042'),
    68:(2,'每股派发现金红利人民币2.2916元（含税）',1,'2.2916'),
    70:(1,'每股派发现金红利人民币0.392元（含税）',1,'0.392'),
    71:(1,'A股每股现金红利人民币0.34626元（含税）',1,'0.34626'),
    72:(1,'每股派发现金红利0.1元（含税）',1,'0.1'),
    73:(1,'每股派发现金红利0.5元（含税）',1,'0.5'),
    74:(2,'每10股派发现金红利4.30元（含税）',10,'4.30'),
    75:(1,'每股派发现金红利0.36元人民币（含税）',1,'0.36'),
    76:(1,'每股派发现金红利0.28元（含税）',1,'0.28'),
    77:(1,'每股派发现金红利人民币0.143元（含税）',1,'0.143'),
    78:(1,'每10股派现金红利3.36元（含税）',10,'3.36'),
    79:(1,'每股派发现金红利0.96元（含税）',1,'0.96'),
    80:(2,'每股派发现金红利人民币0.18762元（含税）',1,'0.18762'),
    81:(2,'每股派发现金红利人民币0.161元（税前）',1,'0.161'),
    82:(2,'每股派发现金红利0.46元（含税）',1,'0.46'),
    83:(1,'每10股派发现金红利人民币1.3元（含税）',10,'1.3'),
    85:(1,'每10股派发现金红利4.9元（含税）',10,'4.9'),
    86:(2,'每股派发现金红利0.29元（含税）',1,'0.29'),
    87:(1,'每股派发现金红利0.10元（含税）',1,'0.10'),
}
PAY = {65:'2025-07-18',66:'2014-07-11',68:'2025-06-06',70:'2019-07-31',
       71:'2024-11-01',72:'2023-06-16',73:'2017-06-21',74:'2026-06-15',
       75:'2017-07-14',76:'2021-03-09',77:'2014-06-17',78:'2013-07-12',
       79:'2018-06-07',80:'2014-07-02',81:'2019-06-26',82:'2021-06-28',
       83:'2020-06-18',85:'2021-06-10',86:'2025-06-06',87:'2023-05-31'}
TABLE_PAGES = {65:2,68:2,70:2,71:2,72:2,73:2,74:2,75:2,76:2,79:1,
               81:2,82:2,83:2,85:2,86:2,87:2}
TAX_PAGES = {65:[2,3],66:[2,3],68:[2,3],70:[2],71:[2,3],72:[2],73:[2],
             74:[3],75:[2,3],76:[2,3],77:[2],78:[2],79:[2,3],80:[2],
             81:[2,3],82:[3],83:[2,3],85:[3],86:[2,3],87:[2,3]}
INITIAL_NET = {65:'0.32',66:'0.26640',68:'2.2916',70:None,71:None,72:'0.1',
               73:'0.5',74:'0.43',75:None,76:'0.28',77:'0.13585',78:'0.3192',
               79:'0.96',80:'0.17824',81:'0.161',82:'0.46',83:'0.13',
               85:'0.49',86:None,87:'0.10'}
LEGACY = {66,77,78,80}
DERIVED_FINAL = {73,79,81,83,85}
ZERO_QUOTES = {74:(2,'公司本次仅进行现金红利分配，不送股，不转增股本'),
               83:(1,'公司本次仅进行现金红利分配，无送股和转增分配'),
               85:(2,'公司本次仅进行现金红利分配，无送股和转增分配')}
NOTES = {
    65:'个人初派0.32，最终税档跨页；QFII/沪股通0.288不混。条件模板不证明送转零值。',
    66:'每股现金股利0.28042；初派保留公告0.26640精度，不用算术0.266399替换。初扣5%，最终20/10/5。',
    68:'末期A股人民币2.2916；2.49港元、已派中期2.60港元、全年5.09港元分开。进展公告不替代实施公告。',
    70:'个人税段无初派字面金额，不借居民机构0.392补入。原文税档无括号含、长档免征收，保留原措辞。',
    71:'最终A股0.34626人民币来自实施标题；预案每10股3.587不得替换。个人初派字面金额缺失。113050停转股不是601009股票停牌。',
    72:'个人初派0.1；1个月内（含1个月）原措辞保留；其他主体0.09不混。',
    73:'个人暂不扣缴其个人所得税，初派0.5；短中档由全额/50%乘20%推导，长档免税。',
    74:'明确不送股、不转增；实际每股0.43与摊薄参考0.43即使数值相同仍分开；个人初派0.43。',
    75:'A股0.36人民币，H股另行；个人段无初派字面金额，不用居民机构0.36或QFII0.324填入。',
    76:'个人现金红利按照每股0.28元派发；最终税档跨页；H股另行，其他主体0.252不混。',
    77:'初扣5%、初派0.13585；按实际税负20%/10%补缴指最终总税负，不能再加初扣5%；长档5%。',
    78:'每10股3.36；除息7月5日、现金7月12日分开。初扣5%，初派0.3192，最终20/10/5。',
    79:'初派0.96；短中档按计入比例乘20%推导，限售/QFII0.8640不作个人初派。',
    80:'可读实施公告支持部分字段；关联1200008448为HTTP200非PDF，未核读，不得升齐备。初派原精度0.17824；股东会决议披露原载2013年6月19日与2014审议时间不一致，保留异常。',
    81:'A股税前0.161；初派0.161，最终由计入比例乘20%推导。191011转股停牌不是601818股票停牌。H股另行。',
    82:'个人初派0.46；最终按税龄0.368/0.414/0.46另列，不能当作初派；其他主体0.414不混。',
    83:'实际每股0.13与摊薄参考0.1293分开；明确无送股转增，发行人条款齐备。短中档按计入比例乘20%推导。',
    85:'实际每股0.49与摊薄参考0.4896分开；明确无送股转增。最终短中档由计入比例乘20%推导。',
    86:'普通A股每股0.29；个人段未载初派字面额，不能从居民企业0.29补入；优先股代码不改本次股类。',
    87:'个人初派保留0.10；具体实际税负段明确20/10/0，不误标成仅推导；QFII0.090不混。',
}


def date_quotes(i,doc):
    if i in TABLE_PAGES:
        p = TABLE_PAGES[i]; text = norm(doc['pages'][p-1]['text'])
        matches = list(re.finditer(r'股份类别股权登记日.*?现金红利发放日A股\d{4}/\d+/\d+[-－]\d{4}/\d+/\d+\d{4}/\d+/\d+',text))
        assert matches
        literal = matches[-1][0]
        if len(matches)>1: literal = '三、相关日期'+literal
        return [evidence(doc,p,literal)]
    p = {66:3,77:3,78:3,80:3}[i]
    label = '除息日和现金红利发放日' if i == 77 else '现金红利发放日'
    literal = re.search(label+r'[:：]?\d{4}年\d+月\d+日',norm(doc['pages'][p-1]['text']))[0]
    return [evidence(doc,p,literal)]


def record():
    spec = checked_spec(); batch,pub,_ = batch_scope(spec,'batch03')
    pack = json.loads((pub/'visual_pack.json').read_text()); sheets = json.loads((pub/'reading_sheets.json').read_text())
    assert list(CASH) == batch['event_indices'] == [e['index'] for e in pack]
    events = []
    for original in pack:
        e = {k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']}; i = e['index']
        doc = next(d for d in original['documents'] if d['announcement_id'] == e['source_id'])
        q = lambda p,s:evidence(doc,p,s)
        fields = {k:field(None,[]) for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']}
        p,literal,unit,amount = CASH[i]
        fields['gross_cash_per_share'] = field(str(Decimal(amount)/unit),[q(p,literal)],'EXPLICIT_A_SHARE_CNY_PRETAX_HEADING' if i == 71 else 'EXPLICIT_PER_UNIT',unit,amount)
        fields['cash_pay_date_announced'] = field(PAY[i],date_quotes(i,doc))
        if i in ZERO_QUOTES:
            p,literal = ZERO_QUOTES[i]; zeros = [q(p,literal)]
            for k in ['bonus_per_share','transfer_per_share']: fields[k] = field('0',zeros,'EXPLICIT_NEGATIVE',1,'0')
            for k in ['share_credit_date_announced','first_trading_date_announced']:
                fields[k] = dict(value=None,status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',evidence=zeros,reason='Explicitly no bonus or capital transfer shares')
        tax = dict(investor_scope='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market',
            initial_withholding_rate='0.05' if i in LEGACY else '0',initial_withholding_basis='EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
            final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0.05' if i in LEGACY else '0'),
            final_rates_basis='DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE' if i in DERIVED_FINAL else 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES',
            initial_net_cash_per_share_announced=INITIAL_NET[i],initial_net_cash_evidence=[],
            final_net_cash_per_share_announced=dict(one_month_inclusive='0.368',over_one_month_through_one_year_inclusive='0.414',over_one_year='0.46') if i == 82 else None,
            supplement_per_share_announced=None,supplement_per_share_derived=None,bonus_tax_basis_per_share=None,
            capital_transfer_tax_status='UNKNOWN',capital_transfer_tax_evidence=[],account_tax_deduction_verified=False,
            evidence=[q(n,re.sub(r'^\s*\d+\s*\n','',doc['pages'][n-1]['text'])) for n in TAX_PAGES[i]])
        excluded = []
        if i == 68:
            excluded.append(dict(role='HKD_DECLARED_INTERIM_OR_ANNUAL_NOT_CURRENT_A_CNY',value='2.49/2.60/5.09',evidence=[q(n,doc['pages'][n-1]['text']) for n in [1,2]]+[evidence(next(d for d in original['documents'] if d['source_role'] == 'SUPPLEMENTARY'),1,next(d for d in original['documents'] if d['source_role'] == 'SUPPLEMENTARY')['pages'][0]['text'])]))
        if i in [71,81]:
            supplementary = next(d for d in original['documents'] if d['source_role'] == 'SUPPLEMENTARY')
            excluded.append(dict(role='EARLIER_PLAN_OR_CONVERTIBLE_STATUS_NOT_STOCK_STATUS',value='3.587/113050' if i == 71 else '1.61/191011',
                evidence=[evidence(supplementary,n,p['text']) for n,p in enumerate(supplementary['pages'],1)]))
        if i in [74,83,85]:
            value = {74:'0.43',83:'0.1293',85:'0.4896'}[i]
            excluded.append(dict(role='DILUTED_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND',value=value,evidence=[q(2,doc['pages'][1]['text'])]))
        conflicts = []
        if i == 80:
            conflicts.append(dict(kind='MEETING_DISCLOSURE_YEAR_INCONSISTENCY_NOT_CORRECTED',announced_meeting='2014-06-18',announced_disclosure='2013-06-19',evidence=[q(1,doc['pages'][0]['text'])]))
        readable = original['all_associated_documents_readable']
        e.update(fields=fields,implementation_source_id=doc['announcement_id'],documents=original['documents'],tax_terms=tax,
            excluded_roles=excluded,source_conflicts=conflicts,allocation_rounding_evidence=[],
            reading_sheets=[s for s in sheets if s['index'] == i],visual_reviewed=True,
            visual_review_scope='AVAILABLE_PDF_PAGES_ONLY',all_associated_documents_reviewed=readable,
            unavailable_source_ids=[d['announcement_id'] for d in original['documents'] if not d['source_available']],
            review_notes=NOTES[i],issuer_terms_complete=i in ZERO_QUOTES and readable,primary_terms_reviewed=i in ZERO_QUOTES and readable,
            approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,new_pnl_computed=False,full_strategy_replay_qualified=False)
        events.append(e)
    output = dict(phase='v30-batch03',registration_commit=REGISTRATION,format_handling_commit='3a01aa0',
        reviewed_at=datetime.now(timezone.utc).isoformat(),reviewer='Codex available-page visual and text review; same-agent independent code path to follow',
        visual_pack_sha256=sha(pub/'visual_pack.json'),reading_sheets_sha256=sha(pub/'reading_sheets.json'),events=events,
        associated_documents=24,readable_pdfs_reviewed=23,unreadable_documents=1,all_associated_documents_reviewed=False,
        network_requests=0,full178_review_complete=False,full216_review_complete=False,new_pnl_computed=False,qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json',output)
    print(dict(events=len(events),issuer_complete=sum(e['issuer_terms_complete'] for e in events),unreadable_documents=1))


if __name__ == '__main__': record()
