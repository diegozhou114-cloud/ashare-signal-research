"""Record batch06 after reading all 20 PDFs, 59 pages and 20 visual sheets."""
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import re

from prepare_source_terms_v30 import REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm
from asr_source_terms_v30 import SCOPE

CASH={132:(1,'1.00','每10股派1.00元人民币现金（含税'),
 133:(2,'1.00','每10股派1.00元人民币现金（含税'),
 135:(1,'0.190000','每10股派0.190000元人民币现金（含税'),
 136:(1,'0.70','每10股派发0.70元人民币现金（含税'),
 137:(1,'6.000000','每10股派6.000000元人民币现金（含税'),
 138:(1,'12.000000','每10股派12.000000元人民币现金（含税'),
 139:(2,'0.200000','每10股派0.200000元人民币现金（含税'),
 140:(1,'0.30','每10股派0.30元人民币现金（含税'),
 142:(1,'1.50','每10股派人民币1.50元现金（含税'),
 143:(2,'0.10','每10股派0.10元人民币现金（含税'),
 144:(1,'0.5','每10股送0.5股、派发现金0.5元(含税'),
 145:(1,'4.000000','每10股派4.000000元人民币现金（含税'),
 146:(1,'22.00','每10股派22.00元人民币现金（含税'),
 147:(1,'1','每10股派1元人民币现金（含税'),
 148:(2,'5.000000','每10股派5.000000元人民币现金（含税'),
 149:(1,'7.500000','每10股派7.500000元人民币现金（含税'),
 150:(1,'1.30','每10股派1.30元人民币现金（含税'),
 151:(1,'1.00','每10股派发现金红利1.00元人民币（含税）'),
 152:(1,'0.20','每10股派0.20元人民币现金（含税'),
 153:(2,'1.100000','每10股派1.100000元人民币现金（含税')}
ZEROS={132:(1,'不送红股，不以公积金转增股本'),
 133:(1,'不送红股，不进行资本公积金转增股本'),
 135:(1,'公司2019年度不进行资本公积金转增股本'),
 138:(1,'不送红股，不以公积金转增股本'),
 140:(1,'不送红股、不以公积金转增股本'),
 143:(1,'不进行资本公积金转增股本'),
 144:(1,'资本公积金不转增股本'),
 148:(1,'本次不送红股，也不进行资本公积金转增股本'),
 150:(1,'本年度不进行资本公积金转增股本'),
 153:(1,'送红股0股（含税），不以公积金转增股本')}
COMPLETE={132,133,138,140,148,153}
INITIAL={133:'1.00',136:'0.70',140:'0.3',144:'0.50',147:'0.95',148:'5.000000',151:'0.95',152:'0.19'}
SUPPLEMENT={132:('0.20','0.10'),133:('0.20','0.10'),135:('0.038000','0.019000'),
 136:('0.14','0.07'),137:('1.200000','0.600000'),138:('2.400000','1.200000'),
 139:('0.040000','0.020000'),140:('0.06','0.03'),142:('0.300000','0.150000'),
 143:('0.02','0.01'),144:('0.20','0.10'),145:('0.800000','0.400000'),
 146:('4.40','2.20'),147:('0.15','0.05'),148:('1.000000','0.500000'),
 149:('1.500000','0.750000'),150:('0.26','0.13'),151:('0.15','0.05'),
 152:('0.03','0.01'),153:('0.220000','0.110000')}
BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']
NOTES={132:'实施1.00/10，不送不转；初派字面额未知。',
 133:'A股现金06-30，B股07-04；1.00/10实际与0.096988除权参考、B股港币0.111000分开；个人范围含可出借限售股，境外个人暂免不套境内。',
 135:'实施0.190000与预案0.19分开；仅明确不转增，送股未知。',
 136:'派发0.70/10；初派0.70；付款句跨2/3页，页脚不混入账户二字。',
 137:'实施6.000000与预案6分开；税档跨页，不推送转零值。',
 138:'实施12.000000，不送不转；个人税段跨页，初派字面额未知。',
 139:'深股通段保留未删除模板提示，不认证深股通资格；转托管通用红股条款不作送股比例证据。',
 140:'A股现金07-14，B股07-18；初派0.3精度保留；B股汇率0.87150不作A股红利。',
 142:'A股派人民币1.50元现金；代派的A股现金红利句适用，H股另行；未公布的期权参数不补。',
 143:'仅明确不转增；派送现金非送股；初派字面额未知。',
 144:'每10股送0.5、派0.5；方案明确公积金不转增，但后文记入、上市及表头称转增，保留源内用语冲突；税基未分拆，不用现金分母推出40%/20%，最终税率未知；碎股随机分配非账户到账。',
 145:'每10股资本公积转增4.000000，明确记入/上市和碎股规则；送股零值、转增税务未载，不据补税推全事件最终税率。',
 146:'实施22.00/10；完整中国证券登记结算公司名的付款句适用；QFII证明截止日不是现金日。',
 147:'初派0.95、补0.15/0.05，长档无需补缴仍初扣5%；没有送转零值。',
 148:'A股07-07现金，B股07-11；实际5.000000/10，不送不转；B股汇率0.8433不混用，原文空白日期不补。',
 149:'7.500000/10，个人段跨1/2页；不推送转零值。',
 150:'只明确不转增；股权激励限售股自派不套普通无限售流通股。',
 151:'仅载无限售流通股个人适用；初派0.95，长档最终5%；无送转零值。',
 152:'一般个人/基金净额0.18与具体无限售流通股先派0.19分开，按后者计算初扣5%，长档最终5%；无送转零值。',
 153:'实际1.100000/10，明确送红股0、不转增；0.109565为除权参考，转债7.98和期权6.01非实际红利或本账户成交。'}


def payment(doc,e):
    if e['index']==136:
        return [evidence(doc,2,'公司此次委托中国结算深圳分公司代派的股息将于2018年6月8日通过股东托管证券公司（或其他托管公司）直接划入其资金账'),evidence(doc,3,'户。')]
    for p in doc['pages']:
        m=re.search(r'(?:本公司|公司)此次委托中国(?:证券登记结算有限责任公司|结算)深圳分公司代派的(?:A股股东|A股)?(?:现金红利|股息)将于.*?直接划入其资金账户[。.]',norm(p['text']))
        if m:return [evidence(doc,p['page'],m[0])]
    raise AssertionError(('No complete A-share payment clause',e['index']))


def record():
    spec=checked_spec();batch,pub,_=batch_scope(spec,'batch06')
    pack=json.loads((pub/'visual_pack.json').read_text());sheets=json.loads((pub/'reading_sheets.json').read_text())
    assert list(CASH)==batch['event_indices']==[e['index'] for e in pack]
    events=[]
    for original in pack:
        e={k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']};i=e['index']
        doc=next(d for d in original['documents'] if d['announcement_id']==e['source_id'])
        q=lambda p,s:evidence(doc,p,s)
        fields={k:field(None,[]) for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']}
        p,a,literal=CASH[i];fields['gross_cash_per_share']=field(str(D(a)/10),[q(p,literal)],'EXPLICIT_PER_UNIT',10,a)
        if i in ZEROS:
            p,literal=ZEROS[i];zero=[q(p,literal)]
            fields['transfer_per_share']=field('0',zero,'EXPLICIT_NEGATIVE',1,'0')
            if i in COMPLETE:
                fields['bonus_per_share']=field('0',zero,'EXPLICIT_NEGATIVE',1,'0')
                for k in ['share_credit_date_announced','first_trading_date_announced']:
                    fields[k]=dict(value=None,status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',reason='Explicit no bonus and no transfer; no new shares',evidence=zero)
        if i==144:fields['bonus_per_share']=field('0.05',[q(1,'每10股送0.5股、派发现金0.5元(含税')],'EXPLICIT_PER_UNIT',10,'0.5')
        rounding=[];conflicts=[]
        if i in [144,145]:
            rounding=[q(2,doc['pages'][1]['text'])]
        if i==144:
            conflicts=[dict(kind='BONUS_VERSUS_TRANSFER_WORDING_UNRESOLVED',evidence=[q(1,'资本公积金不转增股本'),q(1,'每10股送0.5股、派发现金0.5元(含税'),q(2,'公司此次转增的股份将于2017年6月6日直接计入股东证券账户'),q(2,'本次转增股份的无限售流通股上市日(红利发放日)：2017年6月6日'),q(3,'资本公积金转增股本前')])]
        if i==145:
            fields['transfer_per_share']=field('0.400000',[q(1,'以资本公积金向全体股东每10股转增4.000000股')],'EXPLICIT_PER_UNIT',10,'4.000000')
            fields['share_credit_date_announced']=field(e['ex_date'],[q(2,'本次所送（转）股于2018年5月29日直接记入股东证券账户')])
            fields['first_trading_date_announced']=field(e['ex_date'],[q(2,'本次所送（转）的无限售条件流通股的起始交易日为2018年5月29日')])
        fields['cash_pay_date_announced']=field(e['ex_date'],payment(doc,e))
        initial=INITIAL.get(i);old=i in [147,151,152];mixed=i in [144,145]
        amounts=SUPPLEMENT[i];long='不需要补缴税款' if i==144 else '不需补缴税款'
        tax=dict(investor_scope=SCOPE,source_id=doc['announcement_id'],initial_withholding_rate=None if i==144 else '0.05' if old else '0',
            initial_withholding_basis='UNKNOWN_MIXED_CASH_AND_BONUS_TAX_BASE' if i==144 else 'DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if initial else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
            final_rates=None if mixed else dict(zip(BANDS,['0.2','0.1','0.05' if old else '0'])),
            final_rates_basis=('UNKNOWN_MIXED_CASH_AND_BONUS_TAX_BASE' if i==144 else 'UNKNOWN_CASH_AND_CAPITAL_TRANSFER_TAX_SCOPE') if mixed else 'DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT',
            initial_net_cash_per_share_announced=str(D(initial)/10) if initial else None,
            initial_net_cash_announced_units=dict(unit_shares=10,literal_amount=initial) if initial else None,
            initial_net_cash_evidence=[],final_net_cash_per_share_announced=None,
            supplement_per_share_announced=dict(zip(BANDS,[str(D(v)/10) for v in amounts]+['0'])),
            supplement_announced_units=dict(unit_shares=10,literal_amounts=dict(zip(BANDS,list(amounts)+[None])),over_one_year_clause=long),
            supplement_per_share_derived=None,bonus_tax_basis_per_share=None,capital_transfer_tax_status='UNKNOWN',capital_transfer_tax_evidence=[],
            account_tax_deduction_verified=False,evidence=[q(p['page'],p['text']) for p in doc['pages']])
        roles=[]
        if i==133:roles=[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.096988',1),('OTHER_SHARE_CLASS_HKD_EX_PRICE','0.111000',4)]
        if i==140:roles=[('OTHER_SHARE_CLASS_FX_NOT_A_SHARE_CASH','0.87150',2)]
        if i==148:roles=[('OTHER_SHARE_CLASS_FX_NOT_A_SHARE_CASH','0.8433',2)]
        if i==152:roles=[('GENERAL_NET_NOT_SPECIFIC_UNRESTRICTED_PERSONAL_INITIAL','0.18',1)]
        if i==153:roles=[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.109565',3),('CONVERTIBLE_CONVERSION_PRICE_NOT_DIVIDEND','8.09/7.98',3),('OPTION_EXERCISE_PRICE_NOT_ACCOUNT_EXECUTION','6.12/6.01',4)]
        excluded=[dict(role=r,value=v,evidence=[q(p,doc['pages'][p-1]['text'])]) for r,v,p in roles]
        if i==139:excluded.append(dict(role='UNREMOVED_STOCK_CONNECT_TEMPLATE_NOT_ELIGIBILITY',value='请上市公司根据自身是否属于深股通标的证券',evidence=[q(2,doc['pages'][1]['text'])]))
        e.update(fields=fields,implementation_source_id=doc['announcement_id'],documents=original['documents'],tax_terms=tax,
            excluded_roles=excluded,source_conflicts=conflicts,source_corrections=[],allocation_rounding_evidence=rounding,
            reading_sheets=[s for s in sheets if s['index']==i],visual_reviewed=True,all_associated_documents_reviewed=True,
            review_notes=NOTES[i],issuer_terms_complete=i in COMPLETE,primary_terms_reviewed=i in COMPLETE,
            approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,new_pnl_computed=False,full_strategy_replay_qualified=False)
        events.append(e)
    result=dict(phase='v30-batch06',registration_commit=REGISTRATION,reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Codex full-page visual and text review; same-agent independent code path to follow',
        visual_pack_sha256=sha(pub/'visual_pack.json'),reading_sheets_sha256=sha(pub/'reading_sheets.json'),events=events,
        associated_documents=20,readable_pdfs_reviewed=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        network_requests=0,full178_review_complete=False,full216_review_complete=False,new_pnl_computed=False,qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json',result);print(dict(events=len(events),issuer_complete=sum(e['issuer_terms_complete'] for e in events)))


if __name__=='__main__':record()
