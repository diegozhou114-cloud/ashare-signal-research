"""Encode batch05 after the 26 PDFs, 89 pages and 29 sheets were read."""
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import re

from prepare_source_terms_v30 import REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm
from asr_source_terms_v30 import SCOPE

CASH = {108:(1,1,'0.10','每股派发现金红利0.10元（含税）'),
    109:(2,1,'0.16','每股派发现金红利0.16元（含税）'),
    110:(1,1,'0.4','每股派发现金红利0.4元（含税）'),
    111:(1,10,'1.450','每10股派1.450元人民币现金（含税'),
    112:(1,10,'2.4600','每10股派2.4600元人民币现金（含税'),
    115:(1,10,'0.30','每10股派发现金红利0.30元人民币现金（含税'),
    116:(1,10,'0.472','每10股派0.472元人民币现金（含税'),
    118:(2,10,'3.2','每10股派发现金红利人民币3.2元（含税）'),
    119:(1,10,'12.00','每10股派12.00元（含税'),
    120:(1,10,'1.00','每10股派1.00元（含税'),
    121:(1,10,'1.00','每10股派1.00元人民币现金（含税'),
    122:(3,10,'1.70','每10股派1.70元人民币现金（含税'),
    123:(1,10,'1.00','每10股派1.00元人民币现金（含税'),
    125:(1,10,'0.1','每10股派0.1元人民币现金（含税'),
    126:(1,10,'1.00','每10股派1.00元人民币现金（含税'),
    127:(2,10,'0.500000','每10股派0.500000元人民币现金（含税'),
    128:(1,10,'1.00','每10股派1.00元人民币现金（含税'),
    129:(1,10,'4.500000','每10股派4.500000元人民币现金。（含税'),
    130:(1,10,'1.00','每10股派发现金红利1.00元（含税'),
    131:(1,10,'20.51','每10股派20.51元人民币现金（含税）')}
ZEROS={109:(2,'公司本次仅进行现金红利分配，不进行资本公积金转增股本，不送红股'),
    111:(1,'不送红股，不以公积金转增股本'),112:(1,'不送红股，不以公积金转增股本'),
    116:(1,'本年度公司不送股，不进行公积金转增股本'),
    118:(2,'不送红股，不以公积金转增股本'),
    122:(1,'公司2024年度不送红股，不以资本公积金转增股本'),
    126:(1,'2014年上半年度不进行公积金转增股本'),
    127:(1,'不送红股，不进行公积金转增股本')}
INITIAL={109:(1,'0.16'),110:(1,'0.4'),115:(10,'0.285'),120:(10,'0.95'),
    121:(10,'0.95'),123:(10,'0.95'),125:(10,'0.1'),126:(10,'0.95'),129:(10,'4.275000')}
SUPPLEMENT={111:('0.290','0.145'),112:('0.4920','0.2460'),115:('0.045','0.015'),
    116:('0.0944','0.0472'),118:('0.64','0.32'),119:('2.40','1.20'),
    120:('0.15','0.05'),121:('0.15','0.05'),122:('0.34','0.17'),
    123:('0.15','0.05'),125:('0.02','0.01'),126:('0.15','0.05'),
    127:('0.100000','0.050000'),128:('0.2','0.1'),129:('0.675000','0.225000'),
    130:('0.20','0.1'),131:('4.102','2.051')}
BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']
NOTES={108:'税前0.10；自然人仅载税率，初派字面金额缺失；送转零值未明示。',
    109:'实际0.16与除权参考约0.16分角色；明确不送不转、个人初派0.16；不是账户收款认证。',
    110:'实施现金0.4；先前停转股提示的送转零值另列，不填实施字段；111017暂停转股不是股票停牌。',
    111:'实施每10股1.450保留精度；初派字面金额缺失；补税0.290/0.145推导最终税率。转债价不是现金。',
    112:'实施2.4600与董事会2.46分别保留；补税0.4920/0.2460跨页；普通A股不混优先股。',
    115:'A股现金6月5日，B股6月9日；A股付款句跨页。初扣5%，最终20/10/5；境外个人暂免不套境内。补充发行底价不作成交，补充零值不填实施。',
    116:'实施0.472/10；个人段跨页眉，引用保留原页与offset；补税换算保留每10股原精度。',
    118:'A股实施，H股另行；A股现金句跨3/4页；含税3.2/10与期权参数分开。',
    119:'最终12.00/10；无明确送转零值；条件性激励调整不是本次送股。',
    120:'先派0.95/10，初扣5%；超过一年无需补缴仍已扣5%，不是免税。',
    121:'先派0.95/10，补0.15/0.05/无需，最终20/10/5；送转零值未知。',
    122:'实际1.70/10与截取七位除权0.1689969分开；补税推导；停转股与转股价不是股票停牌或实派。',
    123:'已取消简式权益变动报告与补充均为大股东减持，非分红更正；保留全部14页，减持成交不作本账户成交。',
    125:'A股7月8日现金，B股7月12日不混；先派0.1/10为明确个人金额，无送转零值。',
    126:'明确只不转增，送股仍未知；初派跨页，每10股0.95，最终长档5%。',
    127:'实施0.500000/10，补税0.100000/0.050000保留原精度；回购上限16→15.95非本账户成交。',
    128:'个人税段跨页；0.2/0.1每10股补税推导，不当直接税率。',
    129:'每10股4.500000，初派4.275000，补0.675000/0.225000保留精度；最终长档5%。',
    130:'实际1.00/10与其他主体0.900000分开；无送转零值，不用回购基数推账户收益。',
    131:'每10股20.51；4.102/2.051为补税非股息；初派字面金额未知。'}


def all_pages(doc):
    return [evidence(doc,p['page'],p['text']) for p in doc['pages']]


def payment(doc,e):
    if e['index']==115:
        return [evidence(doc,1,'本公司此次委托中国结算深圳分公司代派的A股股东现金红利将于2015年6月5日通过股'),
                evidence(doc,2,'东托管证券公司（或其他托管机构）直接划入其资金账户。')]
    if e['index']==118:
        return [evidence(doc,3,'本公司此次委托中国结算深圳分公司代派的A股股东红利将'),
                evidence(doc,4,'于2021年7月7日通过A股股东托管证券公司（或其他托管机构）直接划入其资金账户。')]
    if e['symbol'].startswith('sh'):
        slash=lambda v:'/'.join(str(int(x)) for x in v.split('-'))
        literal='三、相关日期股份类别股权登记日最后交易日除权（息）日现金红利发放日Ａ股'+slash(e['record_date'])+'－'+slash(e['ex_date'])+slash(e['ex_date'])
        p=2 if e['index'] in [109,110] else 1
        return [evidence(doc,p,literal)]
    # Page boundaries with running page numbers are handled explicitly above.
    for p in doc['pages']:
        m=re.search(r'(?:本公司|公司)此次委托中国结算深圳分公司代派的(?:A股股东)?现金红利将于.*?直接划入其资金账户[。.]',norm(p['text']))
        if m:return [evidence(doc,p['page'],m[0])]
    raise AssertionError(('No complete applicable payment clause',e['index']))


def record():
    spec=checked_spec();batch,pub,_=batch_scope(spec,'batch05')
    pack=json.loads((pub/'visual_pack.json').read_text());sheets=json.loads((pub/'reading_sheets.json').read_text())
    assert list(CASH)==batch['event_indices']==[e['index'] for e in pack]
    events=[]
    for original in pack:
        e={k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']};i=e['index']
        doc=next(d for d in original['documents'] if d['announcement_id']==e['source_id'])
        q=lambda p,s:evidence(doc,p,s)
        fields={k:field(None,[]) for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']}
        p,u,a,literal=CASH[i];fields['gross_cash_per_share']=field(str(D(a)/u),[q(p,literal)],'EXPLICIT_PER_UNIT',u,a)
        if i in ZEROS:
            p,literal=ZEROS[i];zero=[q(p,literal)]
            fields['transfer_per_share']=field('0',zero,'EXPLICIT_NEGATIVE',1,'0')
            if i!=126:
                fields['bonus_per_share']=field('0',zero,'EXPLICIT_NEGATIVE',1,'0')
                for k in ['share_credit_date_announced','first_trading_date_announced']:
                    fields[k]=dict(value=None,status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',reason='Explicit no bonus and no transfer; no new shares',evidence=zero)
        complete=i in ZEROS and i!=126
        fields['cash_pay_date_announced']=field(e['ex_date'],payment(doc,e))
        initial=INITIAL.get(i);old=i in [115,120,121,123,126,129]
        supplement=SUPPLEMENT.get(i)
        tax=dict(investor_scope=SCOPE,source_id=doc['announcement_id'],initial_withholding_rate='0.05' if old else '0',
            initial_withholding_basis='DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if old or i==125 else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
            final_rates=dict(zip(BANDS,['0.2','0.1','0.05' if old else '0'])),
            final_rates_basis='DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT' if supplement else 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES',
            initial_net_cash_per_share_announced=str(D(initial[1])/initial[0]) if initial else None,
            initial_net_cash_announced_units=dict(unit_shares=initial[0],literal_amount=initial[1]) if initial else None,
            initial_net_cash_evidence=[],final_net_cash_per_share_announced=None,
            supplement_per_share_announced=dict(zip(BANDS,[str(D(v)/10) for v in supplement]+['0'])) if supplement else None,
            supplement_announced_units=dict(unit_shares=10,literal_amounts=dict(zip(BANDS,list(supplement)+[None])),over_one_year_clause='不需补缴税款') if supplement else None,
            supplement_per_share_derived=None,bonus_tax_basis_per_share=None,capital_transfer_tax_status='UNKNOWN',
            capital_transfer_tax_evidence=[],account_tax_deduction_verified=False,evidence=all_pages(doc))
        excluded=[]
        if i in [109,122]:
            excluded.append(dict(role='DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION',value='0.16' if i==109 else '0.1689969',evidence=[q(2,doc['pages'][1]['text'])]))
        if i==111:
            excluded.append(dict(role='CONVERTIBLE_CONVERSION_PRICE_NOT_DIVIDEND',value='11.77/11.63',evidence=[q(2,doc['pages'][1]['text'])]))
        for other in original['documents']:
            if other['announcement_id']==e['source_id']:continue
            role={110:'EARLIER_CONVERTIBLE_STOP_NOT_FINAL_IMPLEMENTATION',115:'FINANCING_PRICE_SUPPLEMENT_NOT_IMPLEMENTATION',
                122:'CONVERTIBLE_STOP_NOT_STOCK_SUSPENSION',123:'CANCELLED_OWNERSHIP_REPORT_NOT_DIVIDEND_CORRECTION' if other['announcement_id']=='1201095216' else 'OWNERSHIP_SUPPLEMENT_NOT_DIVIDEND_CORRECTION',
                127:'BUYBACK_CAP_NOT_ACCOUNT_EXECUTION'}[i]
            excluded.append(dict(role=role,value={110:'111017',115:'9.85/9.82',122:'127083',123:'6,500/6.12%',127:'16.00/15.95'}[i],evidence=all_pages(other)))
        e.update(fields=fields,implementation_source_id=doc['announcement_id'],documents=original['documents'],tax_terms=tax,
            excluded_roles=excluded,source_conflicts=[],source_corrections=[],allocation_rounding_evidence=[],
            reading_sheets=[s for s in sheets if s['index']==i],visual_reviewed=True,all_associated_documents_reviewed=True,
            review_notes=NOTES[i],issuer_terms_complete=complete,primary_terms_reviewed=complete,
            approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,new_pnl_computed=False,full_strategy_replay_qualified=False)
        events.append(e)
    result=dict(phase='v30-batch05',registration_commit=REGISTRATION,reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Codex full-page visual and text review; same-agent independent code path to follow',
        visual_pack_sha256=sha(pub/'visual_pack.json'),reading_sheets_sha256=sha(pub/'reading_sheets.json'),events=events,
        associated_documents=26,readable_pdfs_reviewed=26,unreadable_documents=0,all_associated_documents_reviewed=True,
        network_requests=0,full178_review_complete=False,full216_review_complete=False,new_pnl_computed=False,qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json',result);print(dict(events=len(events),issuer_complete=sum(e['issuer_terms_complete'] for e in events)))


if __name__=='__main__':record()
