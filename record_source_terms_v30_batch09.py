"""Record the final fixed batch after reading all 20 PDFs, 60 pages and 21 sheets."""
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import re

from prepare_source_terms_v30 import REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm
from asr_source_terms_v30 import SCOPE

CASH={195:(1,'1.00'),196:(1,'6'),197:(1,'4.500000'),198:(1,'5.00'),199:(1,'6.000000'),
 200:(1,'0.400000'),201:(1,'0.110000'),203:(1,'0.10'),204:(1,'1.000000'),205:(1,'10.000000'),
 206:(1,'0.280000'),208:(1,'4.000000'),209:(1,'1.00'),210:(1,'2.0'),211:(2,'1.000000'),
 213:(1,'6.500000'),214:(2,'37.000000'),215:(2,'5.50')}
ZEROS={195:(1,'不送红股，不以资本公积金转增股本'),196:(1,'本年度不送红股，不以资本公积转增股本'),
 197:(1,'本年度不送红股，不以资本公积转增股本'),203:(1,'不送红股，不以公积金转增股本'),
 206:(1,'不以资本公积转增股本，不送红股'),208:(1,'2021年度不送股，也不以资本公积金转增股本'),
 209:(2,'公司不送红股，也不进行资本公积金转增股本'),210:(1,'本年度不以公积金转增股本，不送红股'),
 211:(1,'送红股0股（含税）；不以资本公积金转增股本')}
TRANSFERS={198:(1,'6.00'),199:(1,'2.000000'),205:(1,'10.000000'),213:(1,'5.000000'),214:(2,'4.900000'),215:(2,'5')}
INITIAL={198:'4.75',199:'5.700000',201:'0.110000',204:'1.000000',205:'9.500000',209:'1.00'}
SUPPLEMENT={195:('0.20','0.10'),196:('1.2','0.6'),197:('0.900000','0.450000'),198:('0.75','0.25'),
 199:('0.900000','0.300000'),200:('0.080000','0.040000'),201:('0.022000','0.011000'),203:('0.02','0.01'),
 204:('0.200000','0.100000'),205:('1.500000','0.500000'),206:('0.056000','0.028000'),208:('0.800000','0.400000'),
 209:('0.2','0.10'),210:('0.40','0.20'),211:('0.200000','0.100000'),213:('1.300000','0.650000'),
 214:('7.400000','3.700000'),215:('1.10','0.55')}
BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']
NOTES={195:'现金派发现金红利人民币1.00/10；不送不转。除权参考0.0984427及股权激励限售股自派不套普通账户；期权调价只称后续公告，不补数值。',
 196:'最终6/10；不送不转。其他类别原文跨页也印每10股派6元，原样保留，不改5.4或认作个人初派；普通个人暂不扣缴，补税1.2/0.6。',
 197:'最终4.500000/10；不送不转。参考0.4485744与转债22.42至21.97分开。预案总股本560903311与实施560906569及未变表述不一致，保留源内冲突；不猜测修正或认证PIT。',
 198:'实际5.00/10，初派4.75，初扣5%，转增6.00/10；转增税务与送股零值未知，最终率null；股记入/上市06-06，尾数规则不是账户实际分配。',
 199:'实际6.000000/10，初派5.700000，初扣5%，转增2.000000/10；税务与送股零值未知，最终率null；尾数分配句跨1/2页，原页完整引用。',
 200:'最终0.400000/10与预案0.40精度分开；未单列个人初派；无送转明示零值。',
 201:'实际0.110000/10，初派0.110000；无送转零值。',
 203:'实际0.10/10，不送不转；个人注1与基金后注2税档不混类别；未单列个人初派。',
 204:'实际1.000000/10，先派同额；无送转零值。',
 205:'实际10.000000/10，先派9.500000、初扣5%，资本转增10.000000/10；送股零值/转增税务未知，最终率null。',
 206:'最终0.280000/10，不送红股、不以资本公积转增；税额0.056000/0.028000原精度保留，页眉不改原证据。',
 208:'最终4.000000/10与预案4.00精度分开，不送股、不以资本公积金转增；无个人初派字面额。',
 209:'实际派发现金1.00元人民币现金/10，先派同额；不送红股、不进行资本公积金转增；首发前限售股自派不套普通账户。短档补0.2、中档0.10精度分别保留。',
 210:'实际2.0/10，现金后原有句号再接含税；本年度不以公积金转增、不送红股；个人暂不扣税，未单列初派金额。',
 211:'本次2026半年最终1.000000/10，送红股0且不转增。关联2025年度分红1.20/10和2026-05-27/28属于另一轮事件；26.68/26.56是发行股份购买资产价格，不作本账户成交；实施参考0.0996930与实际0.1分开。全部6页、2PDF核读。',
 213:'实际2018年度6.500000/10，资本转增5.000000/10；转增税务/送股零值未知，最终率null。关联7页激励解禁公告是176人1860750股、2019-06-21，不作本次红利/股记入/上市。实际股票日期2019-07-10，循环进位条件说明保留；首发前限售股自派不套普通账户。全部10页、2PDF核读。',
 214:'最终37.000000/10、转增4.900000/10与预案精度分开；明确不送红股；转增税务未知，最终率null。记入句和跨页尾数规则保留；表中四舍五入汇总规则不套账户分配，138687股是员工注销、232520957是公司EPS分母。',
 215:'实际5.50/10，转增5/10；无送股零值和转增税务，最终率null。循环进位说明保留；公司161196000股分母及0.81EPS不作账户分配/红利。'}


def record():
    spec=checked_spec();batch,pub,_=batch_scope(spec,'batch09')
    pack=json.loads((pub/'visual_pack.json').read_text());sheets=json.loads((pub/'reading_sheets.json').read_text())
    assert list(CASH)==batch['event_indices']==[e['index'] for e in pack]
    events=[]
    for original in pack:
        e={k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']};i=e['index']
        docs={d['announcement_id']:d for d in original['documents']};doc=docs[e['source_id']]
        q=lambda p,s:evidence(doc,p,s)
        whole=lambda d,p:evidence(d,p,d['pages'][p-1]['text'])
        fields={k:field(None,[]) for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']}
        p,a=CASH[i]
        literal=('股为基数，向全体股东每10股派发现金红利人民币1.00元（含税）' if i==195 else '每10股派发现金1.00元人民币现金（含税' if i==209 else '每10股派2.0元人民币现金。（含税' if i==210 else '每10股派'+a+'元人民币现金（含税')
        fields['gross_cash_per_share']=field(str(D(a)/10),[q(p,literal)],'EXPLICIT_PER_UNIT',10,a)
        if i in ZEROS:
            p,z=ZEROS[i];zero=[q(p,z)]
            for k in ['bonus_per_share','transfer_per_share']:fields[k]=field('0',zero,'EXPLICIT_NEGATIVE',1,'0')
            for k in ['share_credit_date_announced','first_trading_date_announced']:
                fields[k]=dict(value=None,status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',reason='Explicit no bonus and no transfer; no new shares',evidence=zero)
        if i==214:fields['bonus_per_share']=field('0',[whole(doc,1)],'EXPLICIT_NEGATIVE',1,'0')
        rounding=[]
        if i in TRANSFERS:
            p,a=TRANSFERS[i]
            fields['transfer_per_share']=field(str(D(a)/10),[q(p,'以资本公积金向全体股东每10股转增'+a+'股')],'EXPLICIT_PER_UNIT',10,a)
            rounding=[whole(doc,p) for p in ([1,2] if i==199 else [2,3] if i==214 else [2])]
            for name,pattern in [('share_credit_date_announced',r'本次(?:所(?:送\(转\)|转)股|转增股份)于.*?直接记入股东证券账户'),
                                 ('first_trading_date_announced',r'本次(?:所送\(转\)|所转|转增)的无限售(?:条件)?流通股的起始交易日为[:：]?.*?日')]:
                hits=[(p['page'],m[0]) for p in doc['pages'] for m in re.finditer(pattern,norm(p['text']))]
                assert len(hits)==1,(i,name,hits)
                fields[name]=field(e['ex_date'],[q(*hits[0])])
        payments=[(p['page'],m[0]) for p in doc['pages'] for m in re.finditer(r'(?:本公司|公司)(?:此次|本次)委托(?:中国结算|中国证券登记结算有限责任公司)深圳分公司代派的(?:A股股东|A股)?现金红利将于.*?直接划入其资金账户[。.;；]',norm(p['text']))]
        assert len(payments)==1,(i,payments)
        fields['cash_pay_date_announced']=field(e['ex_date'],[q(*payments[0])])
        initial=INITIAL.get(i);old=i in [198,199,205];mixed=i in TRANSFERS;amounts=SUPPLEMENT[i]
        tax=dict(investor_scope=SCOPE,source_id=doc['announcement_id'],initial_withholding_rate='0.05' if old else '0',
            initial_withholding_basis='DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if initial else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
            final_rates=None if mixed else dict(zip(BANDS,['0.2','0.1','0'])),
            final_rates_basis='UNKNOWN_CASH_AND_CAPITAL_TRANSFER_TAX_SCOPE' if mixed else 'DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT',
            initial_net_cash_per_share_announced=str(D(initial)/10) if initial else None,
            initial_net_cash_announced_units=dict(unit_shares=10,literal_amount=initial) if initial else None,
            initial_net_cash_evidence=[],final_net_cash_per_share_announced=None,
            supplement_per_share_announced=dict(zip(BANDS,[str(D(v)/10) for v in amounts]+['0'])),
            supplement_announced_units=dict(unit_shares=10,literal_amounts=dict(zip(BANDS,list(amounts)+[None])),over_one_year_clause='不需补缴税款'),
            supplement_per_share_derived=None,bonus_tax_basis_per_share=None,capital_transfer_tax_status='UNKNOWN',capital_transfer_tax_evidence=[],
            account_tax_deduction_verified=False,evidence=[whole(doc,p['page']) for p in doc['pages']])
        excluded=[]
        def role(r,v,d,pages):excluded.append(dict(role=r,value=v,evidence=[whole(d,p) for p in pages]))
        if i==195:
            role('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0984427',doc,[2])
            role('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','股权激励限售股',doc,[3])
        if i==196:role('OTHER_INVESTOR_NET_NOT_PERSONAL_INITIAL','6',doc,[1,2])
        if i==197:
            role('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.4485744',doc,[2])
            role('CONVERTIBLE_CONVERSION_PRICE_NOT_ACCOUNT_EXECUTION','22.42/21.97',doc,[3])
        if i in [198,199,205,213,214,215]:
            role('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION',{198:'288,000,000',199:'230,400,000',205:'613,340,000',213:'730,954,500',214:'232,520,957',215:'161,196,000'}[i],doc,[2 if i in [198,205] else 3])
        if i in [209,213]:role('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','首发前限售股',doc,[2])
        if i==211:
            other=docs['1225466697']
            role('OTHER_PERIOD_DIVIDEND_NOT_CURRENT_EVENT','1.20/2026年5月27日/2026年5月28日',other,[2])
            role('ASSET_PURCHASE_ISSUANCE_PRICE_NOT_ACCOUNT_EXECUTION','26.68/26.56',other,[2])
            role('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0996930',doc,[2,3])
        if i==213:
            role('EMPLOYEE_UNLOCK_NOT_CURRENT_SHARE_CREDIT_OR_LISTING','176/1,860,750/2019年6月21日',docs['1206360845'],[1,5,6,7])
        if i==214:
            role('EMPLOYEE_CANCELLATION_NOT_ACCOUNT_ALLOCATION','138,687',doc,[1])
            role('COMPANY_TABLE_ROUNDING_NOT_ACCOUNT_ALLOCATION','四舍五入',doc,[3])
        conflicts=[]
        if i==197:conflicts=[dict(kind='PRINTED_TOTAL_CAPITAL_AND_UNCHANGED_CLAIM_UNRESOLVED',values=['560,903,311','560,906,569'],evidence=[whole(doc,1)],resolved=False)]
        e.update(fields=fields,implementation_source_id=doc['announcement_id'],documents=original['documents'],tax_terms=tax,
            excluded_roles=excluded,source_conflicts=conflicts,source_corrections=[],allocation_rounding_evidence=rounding,
            reading_sheets=[s for s in sheets if s['index']==i],visual_reviewed=True,all_associated_documents_reviewed=True,
            review_notes=NOTES[i],issuer_terms_complete=i in ZEROS,primary_terms_reviewed=i in ZEROS,
            approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,new_pnl_computed=False,full_strategy_replay_qualified=False)
        events.append(e)
    result=dict(phase='v30-batch09',registration_commit=REGISTRATION,reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Codex full-page visual and text review; same-agent independent code path to follow',
        visual_pack_sha256=sha(pub/'visual_pack.json'),reading_sheets_sha256=sha(pub/'reading_sheets.json'),events=events,
        associated_documents=20,readable_pdfs_reviewed=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        network_requests=0,full178_review_complete=False,full216_review_complete=False,new_pnl_computed=False,qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json',result);print(dict(events=len(events),issuer_complete=sum(e['issuer_terms_complete'] for e in events)))


if __name__=='__main__':record()
