"""Record batch07 after reading all 20 PDFs, 63 pages and 21 visual sheets."""
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import re

from prepare_source_terms_v30 import REGISTRATION, checked_spec, batch_scope, sha, write_new
from record_term_review_v26 import evidence, field, norm
from asr_source_terms_v30 import SCOPE

CASH={154:(2,'2.000000'),155:(2,'0.2'),156:(1,'3.60'),157:(1,'7.00'),158:(1,'5.00'),
 159:(2,'5.00'),160:(1,'4.00'),161:(1,'1.00'),162:(2,'1.000000'),163:(1,'0.500000'),
 164:(1,'1.000000'),165:(1,'2'),166:(2,'0.50'),167:(1,'2.000000'),168:(1,'6.00'),
 169:(1,'0.500000'),170:(1,'0.500'),171:(1,'0.2'),172:(1,'1.000000'),173:(2,'3.00')}
ZEROS={154:[(2,'不进行资本公积金转增股本，不送红股')],
 155:[(1,'不送红股，也不以公积金转增股本')],156:[(1,'本次利润分配预案不送红股，不进行资本公积金转增股本')],
 162:[(1,'不送红股，不以资本公积金转增股本')],
 166:[(1,'本次利润分配不送红股，也不以资本公积金转'),(2,'增股本，本次利润分配后尚未分配的利润结转以后年度分配。')],
 167:[(1,'不以资本公积金转增股本，不送红股')],172:[(1,'不进行资本公积转增股本，不送红股')]}
COMPLETE=set(ZEROS)
INITIAL={160:'4.00',161:'1.00',164:'1.000000',165:'1.9',169:'0.500000',170:'0.475',171:'0.19'}
SUPPLEMENT={154:('0.400000','0.200000'),155:('0.04','0.02'),156:('0.72','0.36'),157:('1.40','0.70'),
 158:('1.00','0.50'),159:('1.00','0.50'),160:('2.00','1.00'),161:('0.20','0.10'),
 162:('0.200000','0.100000'),163:('0.100000','0.050000'),164:('0.200000','0.100000'),165:('0.3','0.1'),
 166:('0.10','0.05'),167:('0.400000','0.200000'),168:('1.20','0.60'),169:('0.100000','0.050000'),
 170:('0.075','0.025'),171:('0.03','0.01'),172:('0.200000','0.100000'),173:('0.60','0.30')}
BANDS=['one_month_inclusive','over_one_month_through_one_year_inclusive','over_one_year']
NOTES={154:'实际2.000000/10，不送不转；除权参考0.1984088及折算1.984088非实际红利；转债价格仅指向另公告，不补数值。',
 155:'实际0.2/10，不送不转；普通托管现金09-11。未确权股东09-11至09-18及后续每年12-31前流程另记，不套普通账户；员工激励回购4.487加利息非本账户成交。附件5至7页均读完。',
 156:'实施3.60/10与不送不转方案一致，个人税段跨页；初派字面额未载。',
 157:'实施转增7.00而非预案7；明确送红股0；记入05-30、上市05-30及碎股随机规则可核，资本转增税务未知，最终率null；付款句分号保留。',
 158:'实施5.00/10，付款句分号；送转零值未知。',
 159:'实际5.00/10与除权参考0.4971714分开；不由标题或派息推送转零值。',
 160:'最终每10股送红股6.00股，派4.00元，共享每10股单位；初派4.00、补2.00/1.00，现金与送股税基未分拆，初扣率及最终率未知；记入上市06-07及碎股规则明确。',
 161:'实际1.00/10，初派1.00；送转零值未知。',
 162:'实际1.000000/10，不送不转；除权参考0.0974204及截取不四舍五入规则非实际分红。',
 163:'实际0.500000/10，明确不送红股，资本转增2/10；记入上市06-11，资本转增税务未知；尾数随机及循环进位/转现金模板不作实际分配。',
 164:'实际1.000000/10，个人先派同额；不推送转零值。',
 165:'初派1.9/10、初扣5%，长档不补仍最终5%；股东会原打印2012-05-18，落款2013-05-28，保留不改且不认证PIT；孤立所送转上市句缺行动比例和记入证据，不造送转或上市认证。',
 166:'实际0.50/10，不送不转跨1/2页；除权参考p1同时0.0497067与0.0497066、p4为0.0497066，保留源内冲突，不擅自更正；实际现金条款独立。',
 167:'实施2.000000/10，与不送不转方案一致，初派字面额未载。',
 168:'实际6.00/10，转增4.00/10；送股零值、转增税务未知；记入上市05-20及碎股随机规则可核。',
 169:'初派0.500000/10，初扣0；股本不变非分别明确送转零值。',
 170:'实际0.500/10，初派0.475、初扣5%，最终20/10/5；付款原句为本次本公司委托。',
 171:'实际0.2/10，初派0.19、初扣5%，长档不补不是免税。',
 172:'实施1.000000/10；原文不进行资本公积转增股本，没有金字，明确不送不转。',
 173:'实际3.00/10；付款用中国结算公司，前页定义为中国证券登记结算有限责任公司深圳分公司，附定义引用；送转零值未知。'}


def payment(doc,e):
    for p in doc['pages']:
        m=re.search(r'(?:(?:本公司|公司)此次|本次本公司)委托中国结算(?:深圳分公司|公司)代派的(?:A股股东|A股)?(?:现金红利|股息)将于.*?直接划入其资金账户[。.;；]',norm(p['text']))
        if m:
            quotes=[evidence(doc,p['page'],m[0])]
            if e['index']==173:
                quotes.insert(0,evidence(doc,2,'中国证券登记结算有限责任公司深圳分公司（以下简称“中国结算公司”）'))
            return quotes
    raise AssertionError(('No complete A-share payment clause',e['index']))


def record():
    spec=checked_spec();batch,pub,_=batch_scope(spec,'batch07')
    pack=json.loads((pub/'visual_pack.json').read_text());sheets=json.loads((pub/'reading_sheets.json').read_text())
    assert list(CASH)==batch['event_indices']==[e['index'] for e in pack]
    events=[]
    for original in pack:
        e={k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']};i=e['index']
        doc=next(d for d in original['documents'] if d['announcement_id']==e['source_id'])
        q=lambda p,s:evidence(doc,p,s)
        fields={k:field(None,[]) for k in ['gross_cash_per_share','bonus_per_share','transfer_per_share','cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']}
        p,a=CASH[i]
        literal=('每10股送红股6.00股，派4.00元人民币现金（含税' if i==160 else
                 '每10股派人民币0.500000元现金（含税' if i==169 else '每10股派'+a+'元人民币现金（含税')
        if i==168:literal+='；扣税后'
        fields['gross_cash_per_share']=field(str(D(a)/10),[q(p,literal)],'EXPLICIT_PER_UNIT',10,a)
        if i in ZEROS:
            zero=[q(p,literal) for p,literal in ZEROS[i]]
            for k in ['bonus_per_share','transfer_per_share']:fields[k]=field('0',zero,'EXPLICIT_NEGATIVE',1,'0')
            for k in ['share_credit_date_announced','first_trading_date_announced']:
                fields[k]=dict(value=None,status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',reason='Explicit no bonus and no transfer; no new shares',evidence=zero)
        if i in [157,163]:
            fields['bonus_per_share']=field('0',[q(1,'送红股0股' if i==157 else '不送红股')],'EXPLICIT_NEGATIVE',1,'0')
        if i==160:
            fields['bonus_per_share']=field('0.600',[q(1,'每10股送红股6.00股，派4.00元人民币现金（含税')],'EXPLICIT_PER_UNIT',10,'6.00')
        rounding=[];conflicts=[]
        if i in [157,160,163,168]:
            rounding=[q(2,doc['pages'][1]['text'])]
            if i!=160:
                p,a=(2,'2') if i==163 else (1,'7.00' if i==157 else '4.00')
                clause='以资本公积金向全体股东每10股转增'+a+'股'+('。【注' if i==168 else '')
                fields['transfer_per_share']=field(str(D(a)/10),[q(p,clause)],'EXPLICIT_PER_UNIT',10,a)
            for name,pattern in [('share_credit_date_announced',r'本次所(?:送(?:\(转\))?股|转增股份)于.*?直接记入股东证券账户'),
                                 ('first_trading_date_announced',r'本次所(?:送\(转\)|转)的无限售(?:条件)?流通股的起始交易日为[:：]?.*?日')]:
                hits=[(p['page'],m[0]) for p in doc['pages'] for m in re.finditer(pattern,norm(p['text']))]
                assert len(hits)==1,(i,name,hits)
                fields[name]=field(e['ex_date'],[q(*hits[0])])
        if i==166:
            conflicts=[dict(kind='DILUTED_EX_PRICE_INTERNAL_NUMERIC_CONFLICT_NOT_ACTUAL_CASH',evidence=[q(1,doc['pages'][0]['text']),q(4,doc['pages'][3]['text'])],values=['0.0497067','0.0497066'],resolved=False)]
        fields['cash_pay_date_announced']=field(e['ex_date'],payment(doc,e))
        initial=INITIAL.get(i);old=i in [165,170,171];mixed=i in [157,160,163,168]
        amounts=SUPPLEMENT[i];long='不需补缴税款'
        tax=dict(investor_scope=SCOPE,source_id=doc['announcement_id'],initial_withholding_rate=None if i==160 else '0.05' if old else '0',
            initial_withholding_basis='UNKNOWN_MIXED_CASH_AND_BONUS_TAX_BASE' if i==160 else 'DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if initial else 'EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING',
            final_rates=None if mixed else dict(zip(BANDS,['0.2','0.1','0.05' if old else '0'])),
            final_rates_basis=('UNKNOWN_MIXED_CASH_AND_BONUS_TAX_BASE' if i==160 else 'UNKNOWN_CASH_AND_CAPITAL_TRANSFER_TAX_SCOPE') if mixed else 'DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT',
            initial_net_cash_per_share_announced=str(D(initial)/10) if initial else None,
            initial_net_cash_announced_units=dict(unit_shares=10,literal_amount=initial) if initial else None,
            initial_net_cash_evidence=[],final_net_cash_per_share_announced=None,
            supplement_per_share_announced=dict(zip(BANDS,[str(D(v)/10) for v in amounts]+['0'])),
            supplement_announced_units=dict(unit_shares=10,literal_amounts=dict(zip(BANDS,list(amounts)+[None])),over_one_year_clause=long),
            supplement_per_share_derived=None,bonus_tax_basis_per_share=None,capital_transfer_tax_status='UNKNOWN',capital_transfer_tax_evidence=[],
            account_tax_deduction_verified=False,evidence=[q(p['page'],p['text']) for p in doc['pages']])
        roles={154:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.1984088',1)],
          155:[('UNCONFIRMED_HOLDER_PROCESS_NOT_NORMAL_CUSTODY_PAYMENT','2026年9月18日',3),('EMPLOYEE_BUYBACK_NOT_ACCOUNT_EXECUTION','4.487',1)],
          159:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.4971714',1)],
          162:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0974204',1)],
          165:[('PRINTED_MEETING_DATE_NOT_PIT_CERTIFICATION','2012年5月18日',1),('UNSUPPORTED_STOCK_ACTION_CONDITIONAL_LISTING','2013年6月6日',2)],
          166:[('DILUTED_EX_PRICE_NOT_ACCOUNT_DISTRIBUTION','0.0497067/0.0497066',1)]}.get(i,[])
        excluded=[dict(role=r,value=v,evidence=[q(p,doc['pages'][p-1]['text'])]) for r,v,p in roles]
        e.update(fields=fields,implementation_source_id=doc['announcement_id'],documents=original['documents'],tax_terms=tax,
            excluded_roles=excluded,source_conflicts=conflicts,source_corrections=[],allocation_rounding_evidence=rounding,
            reading_sheets=[s for s in sheets if s['index']==i],visual_reviewed=True,all_associated_documents_reviewed=True,
            review_notes=NOTES[i],issuer_terms_complete=i in COMPLETE,primary_terms_reviewed=i in COMPLETE,
            approval_scope='Issuer clauses only; no account receipt, tax deduction, settlement or strategy certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,new_pnl_computed=False,full_strategy_replay_qualified=False)
        events.append(e)
    result=dict(phase='v30-batch07',registration_commit=REGISTRATION,reviewed_at=datetime.now(timezone.utc).isoformat(),
        reviewer='Codex full-page visual and text review; same-agent independent code path to follow',
        visual_pack_sha256=sha(pub/'visual_pack.json'),reading_sheets_sha256=sha(pub/'reading_sheets.json'),events=events,
        associated_documents=20,readable_pdfs_reviewed=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        network_requests=0,full178_review_complete=False,full216_review_complete=False,new_pnl_computed=False,qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    write_new(pub/'source_review.json',result);print(dict(events=len(events),issuer_complete=sum(e['issuer_terms_complete'] for e in events)))


if __name__=='__main__':record()
