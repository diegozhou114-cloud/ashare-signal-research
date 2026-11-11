"""Record batch08 after reading all 20 PDFs, 64 pages and 22 visual sheets."""
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import re

from prepare_source_terms_v30 import REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm
from asr_source_terms_v30 import SCOPE

CASH={174:(1,'0.500000'),175:(2,'2.700000'),176:(1,'3.00'),177:(1,'7.000000'),
 178:(1,'0.800000'),179:(2,'2.000000'),180:(1,'0.060000'),181:(1,'0.600000'),182:(1,'1.800000'),
 183:(1,'3.000000'),184:(2,'0.3'),185:(1,'3.000000'),186:(1,'0.5'),187:(1,'6.00'),
 189:(1,'1.00'),190:(1,'2.00'),191:(2,'4.0'),192:(2,'3.0'),193:(1,'0.70'),194:(1,'0.800000')}
ZEROS={175:[(1,'不送红股，不以资本公积金转增股本')],176:[(1,'不送红股，不以资本公积金转增股本')],
 177:[(1,'拟不以公积金转增股本，不送红股')],179:[(1,'不送红股，不以公积金转增股本')],
 180:[(1,'公司不实施资本公积金转增股本，不送红股')],181:[(1,'不送红股，不以公积金转增股本')],
 182:[(1,'向全体股东每10股派发现金红利1.8元（含税），送红股0股（含税），不以公积金转增股本。')],
 184:[(1,'不送红股，不以资本公积金转增股本')]}
COMPLETE=set(ZEROS)
TRANSFERS={183:(1,'5.000000'),190:(1,'7'),191:(2,'5'),193:(1,'4.000000'),194:(1,'5.000000')}
INITIAL={177:'7.000000',178:'0.760000',183:'2.850000',185:'3.000000',186:'0.475000',
 189:'1.00',191:'4.0',192:'3.0',193:'0.665000',194:'0.800000'}
SUPPLEMENT={174:('0.100000','0.050000'),175:('0.540000','0.270000'),176:('0.60','0.30'),177:('1.400000','0.700000'),
 178:('0.120000','0.040000'),179:('0.400000','0.200000'),180:('0.012000','0.006000'),181:('0.120000','0.060000'),
 182:('0.360000','0.180000'),183:('0.450000','0.150000'),184:('0.06','0.03'),185:('0.600000','0.300000'),
 186:('0.075','0.025'),187:('1.200000','0.600000'),189:('0.20','0.10'),190:('0.40','0.20'),
 191:('0.8','0.4'),192:('0.6','0.3'),193:('0.105000','0.035000'),194:('0.160000','0.080000')}
BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']
NOTES={174:'实际0.500000/10，初派字面额未单列；无送转零值。',
 175:'最终2.700000/10与预案2.70精度分开，明确不送不转。',
 176:'最终每10股派发现金红利3.00元人民币现金；不送不转；付款为代为派发句式。期权48.99至48.69不是红利或本账户成交。',
 177:'实际7.000000/10，初派同额；拟不以公积转增、不送方案与实施一致，明确零值；税段跨页。',
 178:'实际0.800000/10、初派0.760000，初扣5%，长档不补仍最终5%；104激励对象由公司代收的限售分红非本普通账户流程；未载送转零值。',
 179:'实际2.000000/10，不送不转；除权摊薄0.1986368非实际红利；税注前有重复页眉，不混入数额。',
 180:'实际0.060000/10；不实施资本公积金转增、不送红股，零值可核；税段原标点保留。',
 181:'实际0.600000/10，不送不转；深股通提示未删除，不认证资格；落款印2021-06-06但正文实施2022-06-13，保留冲突，不改为2022或认证PIT。',
 182:'实际1.800000/10跨1/2页，保留两个唯一引用，不改成预案1.8；送红股0与不转增明确；参考0.1794179非实际0.18。',
 183:'现金3.000000/10，资本转增5.000000/10；初派2.850000即初扣5%，但资本转增税务未载，最终率null；记入上市05-11、随机碎股规则可核。',
 184:'实际0.3/10，不送不转；每10参考0.298625及每股0.0298625分开；未来期权/限制股价格调整未列数值不补。',
 185:'实际3.000000/10，先派同额、补0.600000/0.300000；送转零值未知。',
 186:'现金0.5/10、初派0.475000，初扣5%，长档不需要补缴仍最终5%；股本和结构不变不是分别明示送转零值。',
 187:'实际6.00/10；股权激励限售股自派不套无限售流通股；送转零值未知。',
 189:'实际1.00/10，初派1.00，送转零值未知。',
 190:'实际2.00/10，资本转增7/10、记入上市04-09；送股零值和转增税务未知，最终率null；申请日印2018-03-29与2019实施不一致，保留，不作付款/PIT；股本汇总表非账户实际分配。',
 191:'实际4.0/10，初派4.0，转增5/10；记入和新增上市05-29，随机碎股可核；资本转增税务、送股零值未知；限售股自派非本账户。',
 192:'A股每10股3.0元人民币现金后原有句号再接含税，保留；初派3.0；H股另公告不套A股，转债调价另见公告无数值不补；无送转零值。',
 193:'实际0.70/10，初派0.665000、初扣5%，转增4.000000/10；转增税务未知最终率null；表中送股空白不是0，随机碎股非真实到账。',
 194:'最终现金0.800000、转增5.000000，初派0.800000；补税中档跨1/2页并被信息真实性声明打断，原页证据保留；资本转增税务未知，最终率null；授予价9.05至5.98及EPS分母非本账户成交或持仓。'}


def payment(doc,e):
    for p in doc['pages']:
        m=re.search(r'(?:本公司|公司)(?:此次|本次)委托中国结算深圳分公司代(?:派|为派发)的(?:A股股东|A股)?(?:现金红利|股息)将于.*?直接划入其资金账户[。.;；]',norm(p['text']))
        if m:return [evidence(doc,p['page'],m[0])]
    raise AssertionError(('No complete A-share payment clause',e['index']))


def record():
    spec=checked_spec();batch,pub,_=batch_scope(spec,'batch08')
    pack=json.loads((pub/'visual_pack.json').read_text());sheets=json.loads((pub/'reading_sheets.json').read_text())
    assert list(CASH)==batch['event_indices']==[e['index'] for e in pack]
    events=[]
    for original in pack:
        e={k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']};i=e['index']
        doc=next(d for d in original['documents'] if d['announcement_id']==e['source_id'])
        q=lambda p,s:evidence(doc,p,s)
        fields={k:field(None,[]) for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']}
        p,a=CASH[i]
        if i==182:
            cash=[q(1,'每10股派1.800000'),q(2,'元人民币现金（含税；扣税后')]
        else:
            literal=('每10股派发现金红利3.00元人民币现金（含税' if i==176 else
                     '每10股派发现金红利0.3元（含税）' if i==184 else
                     '每10股派3.0元人民币现金。（含税' if i==192 else '每10股派'+a+'元人民币现金（含税')
            cash=[q(p,literal)]
        fields['gross_cash_per_share']=field(str(D(a)/10),cash,'CROSS_PAGE_EXPLICIT_PER_UNIT' if i==182 else 'EXPLICIT_PER_UNIT',10,a)
        if i in ZEROS:
            zero=[q(1,doc['pages'][0]['text'])] if i==182 else [q(p,literal) for p,literal in ZEROS[i]]
            for k in ['bonus_per_share','transfer_per_share']:fields[k]=field('0',zero,'EXPLICIT_NEGATIVE',1,'0')
            for k in ['share_credit_date_announced','first_trading_date_announced']:
                fields[k]=dict(value=None,status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',reason='Explicit no bonus and no transfer; no new shares',evidence=zero)
        rounding=[];conflicts=[]
        if i in TRANSFERS:
            p,a=TRANSFERS[i]
            fields['transfer_per_share']=field(str(D(a)/10),[q(p,'以资本公积金向全体股东每10股转增'+a+'股')],'EXPLICIT_PER_UNIT',10,a)
            rounding=[q(3 if i==191 else 2,doc['pages'][2 if i==191 else 1]['text'])]
            if i==191:
                fields['share_credit_date_announced']=field(e['ex_date'],[q(3,'公司本次转增股份将于2018年5月29日直接记入股东证券账户')])
                fields['first_trading_date_announced']=field(e['ex_date'],[q(2,'新增股份上市日为：2018年5月29日')])
            else:
                for name,pattern in [('share_credit_date_announced',r'本次所(?:送\(转\)|转)股于.*?直接记入股东证券账户'),
                                     ('first_trading_date_announced',r'本次所(?:送\(转\)|转增)的无限售(?:条件)?流通股的起始交易日为[:：]?.*?日')]:
                    hits=[(p['page'],m[0]) for p in doc['pages'] for m in re.finditer(pattern,norm(p['text']))]
                    assert len(hits)==1,(i,name,hits)
                    fields[name]=field(e['ex_date'],[q(*hits[0])])
        if i in [181,190]:
            values=['2021年6月6日','2022年6月13日'] if i==181 else ['2018年03月29日','2019年04月09日']
            conflicts=[dict(kind='PRINTED_SIGNATURE_YEAR_VERSUS_IMPLEMENTATION_UNRESOLVED' if i==181 else 'PRINTED_APPLICATION_YEAR_VERSUS_IMPLEMENTATION_UNRESOLVED',evidence=[q(2,doc['pages'][1]['text'])],values=values,resolved=False)]
        fields['cash_pay_date_announced']=field(e['ex_date'],payment(doc,e))
        initial=INITIAL.get(i);old=i in [178,183,186,193];mixed=i in TRANSFERS
        amounts=SUPPLEMENT[i];long='不需要补缴税款' if i==186 else '不需补缴税款'
        tax=dict(investor_scope=SCOPE,source_id=doc['announcement_id'],initial_withholding_rate='0.05' if old else '0',
            initial_withholding_basis='DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if initial else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
            final_rates=None if mixed else dict(zip(BANDS,['0.2','0.1','0.05' if old else '0'])),
            final_rates_basis='UNKNOWN_CASH_AND_CAPITAL_TRANSFER_TAX_SCOPE' if mixed else 'DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT',
            initial_net_cash_per_share_announced=str(D(initial)/10) if initial else None,
            initial_net_cash_announced_units=dict(unit_shares=10,literal_amount=initial) if initial else None,
            initial_net_cash_evidence=[],final_net_cash_per_share_announced=None,
            supplement_per_share_announced=dict(zip(BANDS,[str(D(v)/10) for v in amounts]+['0'])),
            supplement_announced_units=dict(unit_shares=10,literal_amounts=dict(zip(BANDS,list(amounts)+[None])),over_one_year_clause=long),
            supplement_per_share_derived=None,bonus_tax_basis_per_share=None,capital_transfer_tax_status='UNKNOWN',capital_transfer_tax_evidence=[],
            account_tax_deduction_verified=False,evidence=[q(p['page'],p['text']) for p in doc['pages']])
        roles={176:[('OPTION_EXERCISE_PRICE_NOT_ACCOUNT_EXECUTION','48.99/48.69',3)],
          178:[('RESTRICTED_EMPLOYEE_DIVIDEND_COLLECTION_NOT_ORDINARY_ACCOUNT','104',4)],
          179:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1986368',4)],
          181:[('UNREMOVED_STOCK_CONNECT_TEMPLATE_NOT_ELIGIBILITY','请上市公司根据自身是否属于深股通标的证券',1)],
          182:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1794179',3)],
          184:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0298625',3)],
          187:[('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','股权激励限售股',2)],
          191:[('RESTRICTED_SHARE_SELF_PAYMENT_NOT_ORDINARY_ACCOUNT','首发后限售股、股权激励限售股',3)],
          192:[('OTHER_SHARE_CLASS_ANNOUNCEMENT_NOT_A_SHARE_PAYMENT','H股股东的权益分派另见本公司H股公告',2)],
          194:[('RESTRICTED_GRANT_PRICE_NOT_ACCOUNT_EXECUTION','9.05/5.98',3),('EPS_DENOMINATOR_NOT_ACCOUNT_ALLOCATION','3,158,535,581',3)]}.get(i,[])
        excluded=[dict(role=r,value=v,evidence=[q(p,doc['pages'][p-1]['text'])]) for r,v,p in roles]
        e.update(fields=fields,implementation_source_id=doc['announcement_id'],documents=original['documents'],tax_terms=tax,
            excluded_roles=excluded,source_conflicts=conflicts,source_corrections=[],allocation_rounding_evidence=rounding,
            reading_sheets=[s for s in sheets if s['index']==i],visual_reviewed=True,all_associated_documents_reviewed=True,
            review_notes=NOTES[i],issuer_terms_complete=i in COMPLETE,primary_terms_reviewed=i in COMPLETE,
            approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,new_pnl_computed=False,full_strategy_replay_qualified=False)
        events.append(e)
    result=dict(phase='v30-batch08',registration_commit=REGISTRATION,reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Codex full-page visual and text review; same-agent independent code path to follow',
        visual_pack_sha256=sha(pub/'visual_pack.json'),reading_sheets_sha256=sha(pub/'reading_sheets.json'),events=events,
        associated_documents=20,readable_pdfs_reviewed=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        network_requests=0,full178_review_complete=False,full216_review_complete=False,new_pnl_computed=False,qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json',result);print(dict(events=len(events),issuer_complete=sum(e['issuer_terms_complete'] for e in events)))


if __name__=='__main__':record()
