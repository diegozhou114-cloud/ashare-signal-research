"""Encode the completed stage1 visual review using exact raw-text evidence spans."""
from datetime import datetime,timezone
from decimal import Decimal
import json
import re
import unicodedata

from prepare_term_review_v26 import ROOT,PUB,checked_spec,sha


def norm(s):
    return re.sub(r'\s+','',unicodedata.normalize('NFKC',s))


def evidence(doc,page,literal):
    text=doc['pages'][page-1]['text'];wanted=norm(literal)
    chars=[];offsets=[]
    for i,c in enumerate(text):
        for v in unicodedata.normalize('NFKC',c):
            if not v.isspace():chars.append(v);offsets.append(i)
    canonical=''.join(chars);start=canonical.index(wanted)
    assert canonical.find(wanted,start+1)==-1,('ambiguous quote',doc['announcement_id'],page,literal)
    a=offsets[start];b=offsets[start+len(wanted)-1]+1
    return dict(announcement_id=doc['announcement_id'],source_file=doc['source_file'],source_sha256=doc['source_sha256'],
                page=page,start=a,end=b,quote=text[a:b])


def field(value,quotes,method='EXPLICIT_SOURCE_CLAUSE',unit=None,literal=None):
    if value is None:
        return dict(value=None,status='UNKNOWN',reason='No explicit applicable clause certified in reviewed sources',evidence=[])
    return dict(value=value,status='SOURCE_VERIFIED_ISSUER_TERMS_ONLY',method=method,unit_shares=unit,literal_amount=literal,
                share_class='A',role='CURRENT_IMPLEMENTATION_ACTUAL',evidence=quotes)


def record():
    spec=checked_spec();pack=json.loads((PUB/'stage1_visual_pack.json').read_text())
    sheets=json.loads((PUB/'stage1_reading_sheets.json').read_text());events=[]
    for original in pack:
        e={k:original[k] for k in ['index','symbol','record_date','ex_date','source_id']};i=e['index']
        doc=next(d for d in original['documents'] if d['announcement_id']==e['source_id'])
        q=lambda page,text:evidence(doc,page,text)
        gross=bonus=transfer=None;gq=[];bq=[];tq=[];unit=literal=None;pay=credit=listing=None;pq=[];cq=[];lq=[]
        if i==21:
            transfer='0.4';tq=[q(1,'以资本公积金向全体股东每股转增0.4股')]
            listing='2023-05-29';lq=[q(2,'股份类别股权登记日最后交易日除权（息）日新增无限售条件流通股份上市日Ａ股2023/5/26－2023/5/29 2023/5/29')]
        if i==23:
            gross='1.2';unit=1;literal='1.2';gq=[q(1,'每股派发现'),q(2,'金红利1.2元（含税）')]
            pay='2019-07-12';pq=[q(2,'股份类别股权登记日最后交易日除权（息）日现金红利发放日Ａ股2019/7/11－2019/7/12 2019/7/12')]
        if i==37:
            gross='0.09';unit=1;literal='0.09';gq=[q(1,'每股派'),q(2,'发现金红利0.09元（含税）')]
            pay='2018-07-12';pq=[q(2,'股份类别股权登记日最后交易日除权（息）日现金红利发放日Ａ股2018/7/11－2018/7/12 2018/7/12')]
        if i==51:
            gross='0.04';unit=1;literal='0.04';gq=[q(1,'每股派发现金红利'),q(2,'0.04元（含税）')]
            pay='2026-09-29';pq=[q(2,'股份类别股权登记日最后交易日除权（息）日现金红利发放日Ａ股2026/9/28－2026/9/29 2026/9/29')]
        if i==60:
            gross='0.9';unit=1;literal='0.90';gq=[q(1,'每股派发'),q(2,'现金红利0.90元（含税）')]
            transfer='0.3';tq=[q(2,'以资本公积金向全体股东每股转增0.30股')]
            pay='2021-06-09';listing='2021-06-10'
            pq=[q(2,'股份类别股权登记日最后交易日除权（息）日新增无限售条件流通股份上市日现金红利发放日Ａ股2021/6/8－2021/6/9 2021/6/10 2021/6/9 Ｂ股2021/6/11 2021/6/8 2021/6/16 2021/6/24')];lq=pq
        if i==67:
            gross='0.122';unit=1;literal='0.122';gq=[q(1,'每股派发现'),q(2,'金红利0.122元（含税）')]
            pay='2025-07-01';pq=[q(2,'股份类别股权登记日最后交易日除权（息）日现金红利发放日Ａ股2025/6/30－2025/7/1 2025/7/1')]
        if i==84:
            gross='0.268';unit=1;literal='0.268';gq=[q(1,'每股派发现金股息人民币0.268元（含税）')]
            pay='2013-07-12';pq=[q(2,'本次分红派息的股权登记日为2013年6月20日，除息日为2013年6月21日，现金股息发放日为2013年7月12日')]
        if i==117:
            gross='0.2';unit=10;literal='2';gq=[q(1,'每10股派发现金红利人民币2元（含税）')]
            pay='2013-07-22';pq=[q(2,'本公司此次委托中国结算深圳分公司代派的股息将于2013年7月22日通过A股股东托管证券公司（或其他托管机构）直接划入其资金账户')]
        if i==124:
            transfer='0.3';tq=[q(1,'以资本公积金向全体股东每10股转增3股')]
            credit=listing='2018-10-26';cq=[q(1,'本次所送（转）股于2018年10月26日直接记入股东证券账户')];lq=[q(2,'本次所送（转）的无限售条件流通股的起始交易日为2018年10月26日')]
        if i==141:
            gross='0.1';unit=10;literal='1.00';gq=[q(2,'向全体股东以每10股派1.00元人民币的方式进行利润分配（含税')]
            bonus=transfer='0';bq=[q(2,'不送红股')];tq=[q(2,'不以公积金转增股本')]
            pay='2021-06-04';pq=[q(4,'本公司此次委托中国结算深圳分公司代派的A股股东现金红利将于2021年6月4日通过股东托管证券公司（或其他托管机构）直接划入其资金账户')]
        if i==202:
            transfer='2';tq=[q(1,'以资本公积金向全体股东每10股转增20股')]
            credit=listing='2016-08-30';cq=[q(2,'本次所送（转）股于2016年8月30日直接记入股东证券账户')];lq=[q(2,'本次所送（转）的无限售流通股的起始交易日为2016年8月30日')]
        fields={
            'gross_cash_per_share':field(gross,gq,'CROSS_PAGE_EXPLICIT_PER_UNIT' if len(gq)>1 else 'EXPLICIT_PER_UNIT',unit,literal),
            'bonus_per_share':field(bonus,bq,'EXPLICIT_NEGATIVE' if bonus=='0' else 'EXPLICIT_PER_UNIT',1 if bonus=='0' else None,'0' if bonus=='0' else None),
            'transfer_per_share':field(transfer,tq,'EXPLICIT_NEGATIVE' if transfer=='0' else 'EXPLICIT_PER_UNIT',10 if i in [124,202] else 1 if transfer is not None else None,{'21':'0.4','60':'0.30','124':'3','141':'0','202':'20'}.get(str(i))),
            'cash_pay_date_announced':field(pay,pq),
            'share_credit_date_announced':field(credit,cq),
            'first_trading_date_announced':field(listing,lq)}
        if i==141:
            for f in ['share_credit_date_announced','first_trading_date_announced']:
                fields[f]=dict(value=None,status='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES',reason='Both bonus and transfer explicitly denied; no newly distributed shares',evidence=bq+tq)
        tax=dict(investor_scope='Domestic natural person, unrestricted A shares acquired in public issuance/transfer market',initial_withholding_rate=None,
                 final_rates=None,supplement_per_share_announced=None,account_tax_deduction_verified=False,
                 capital_transfer_tax_status='UNKNOWN',evidence=[])
        # Whole tax sections retain investor scope and precision without synthesizing announcement amounts.
        if i in [23,37,51,60,67,84,117,141]:
            tax['initial_withholding_rate']='0.05' if i in [84,117] else '0'
            tax['final_rates']={'one_month_inclusive':'0.2','over_one_month_through_one_year_inclusive':'0.1','over_one_year':'0.05' if i in [84,117] else '0'}
            taxpages={23:[2,3],37:[3],51:[2,3],60:[2,3],67:[2,3],84:[2,3],117:[1,2],141:[2,3]}[i]
            tax['evidence']=[q(n,doc['pages'][n-1]['text']) for n in taxpages]
        if i==117:tax['supplement_per_share_announced']={'one_month_inclusive':'0.03','over_one_month_through_one_year_inclusive':'0.01','over_one_year':'0'}
        if i==141:tax['supplement_per_share_announced']={'one_month_inclusive':'0.02','over_one_month_through_one_year_inclusive':'0.01','over_one_year':'0'}
        tax['initial_withholding_basis']=('DERIVED_FROM_GROSS_MINUS_INITIAL_NET' if i==117 else 'EXPLICIT_ANNOUNCED_RATE' if i==84 else 'EXPLICIT_TEMPORARY_NO_WITHHOLDING_OR_GROSS_EQUALS_INITIAL_NET' if gross is not None else 'UNKNOWN')
        tax['final_rates_basis']=('DERIVED_FROM_INITIAL_NET_PLUS_ANNOUNCED_SUPPLEMENT' if i in [117,141] else 'EXPLICIT_ANNOUNCED_FINAL_TAX_RATES' if gross is not None else 'UNKNOWN')
        if i==21:
            tax['capital_transfer_tax_status']='NO_TAX_EXPLICIT_ISSUER_STATEMENT'
            tax['evidence']=[q(2,'本次资本公积金转增股本不扣税')]
        notes={
            21:'公告仅明示0.4转增；没有明确现金／送股零值或精确记入日，不补0，不以上市替代记入。',
            23:'现金含税条款跨1／2页；原文没有明确送股／转增零值。自然人税档跨2／3页，其他投资者净额不混用。',
            37:'现金含税条款跨1／2页；送转零值未明确。限制性股票代收现金和自然人流通股不同。',
            51:'现金含税条款跨1／2页（第2页顶有页眉）。送转零值未明确；税档跨2／3页。',
            60:'A股现金0.90与B股美元0.139697分开；6月10日A股上市不当6月9日除权或精确记入。补充发行价调整公告复述权益，不是账户股份到账凭证。送股零值和转增税务未明示。',
            67:'现金含税条款跨1／2页；送转零值未明示；自然人实际派0.122与其他类别净额0.1098分开。',
            84:'现金股息／人民币位置为旧解析器未支持句式。原文5%初扣与20%／10%／5%最终税率分开；不将推导补税作公告直接载额。送转零值未明确。',
            117:'A股每10股2元人民币，先派1.9；公告补税0.3／0.1／无需，每10股单位保留，H股另实施。送转零值未明确。',
            124:'0.3转增、明确记入与上市日；循环进位及相同尾数随机分配，不用总股本表四舍五入推断账户碎股。无明确现金／送股零值或税务免征句。',
            141:'实际派息0.1人民币；按含回购总股本摊薄的除权现金0.099916及每10股0.999167不是实际红利，B股港币1.2085亦排除。明确不送红股／不转增，本次方案与股东大会一致。可确认发行人现金条款，不能确认账户真实收款。',
            202:'每10股转增20股与精确记入／上市；保留循环进位，现金／送股零值和税务仍未知。补充发行价公告落款原印2015年8月31日，与正文2016年度事项不一致，不擅改为2016，不用于PIT时钟。'}[i]
        alternatives=[]
        if i==60:
            alternatives=[dict(role='OTHER_SHARE_CLASS_USD',value='0.139697',evidence=[q(3,'每股派发现金红利0.139697美元（含税）')])]
        if i==141:
            alternatives=[dict(role='VIRTUAL_EX_PRICE_CASH_NOT_ACTUAL_DIVIDEND',value='0.099916',evidence=[q(1,'A股每股现金红利应以0.099916元/股计算')]),
                          dict(role='OTHER_SHARE_CLASS_HKD_PER10',value='1.2085',evidence=[q(3,'每10股派1.2085港币')])]
        rounding=[]
        if i==124:rounding=[q(1,'在送（转）股过程中产生的不足1股的部分，按小数点后尾数由大到小排序依次向股东派发1股（若尾数相同时'),q(2,'则在尾数相同者中由系统随机排序派发）'),q(2,'具体股数以实施完毕后中国结算深圳分公司确认的股数为准')]
        if i==202:rounding=[q(2,'在送（转）股过程中产生的不足1股的部分，按小数点后尾数由大到小排序依次向股东派发1股（若尾数相同时则在尾数相同者中由系统随机排序派发）')]
        e.update(fields=fields,tax_terms=tax,excluded_roles=alternatives,allocation_rounding_evidence=rounding,review_notes=notes,
            documents=original['documents'],reading_sheets=[s for s in sheets if s['index']==i],visual_reviewed=True,
            issuer_terms_complete=(i==141),primary_terms_reviewed=(i==141),approval_scope='Issuer distribution and domestic natural-person unrestricted-A tax terms only; no account receipt certification',
            actual_account_allocation_verified=False,actual_tax_payment_verified=False,books_posted=False,new_pnl_computed=False,
            full_strategy_replay_qualified=False)
        events.append(e)
    result=dict(phase='v26-stage1-all11-unknown-cash',reviewed_at=datetime.now(timezone.utc).isoformat(),reviewer='Codex visual full-page review, not external approval',
                registration_commit='8b16caf',visual_pack_sha256=sha(PUB/'stage1_visual_pack.json'),reading_sheets_sha256=sha(PUB/'stage1_reading_sheets.json'),
                full216_review_complete=False,events=events,network_requests=0,qualified_win_rate=None,status='PAPER_ONLY_BLOCKED')
    target=PUB/'stage1_source_review.json'
    if target.exists():raise ValueError('Do not overwrite source review')
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(dict(events=len(events),cash_verified=sum(e['fields']['gross_cash_per_share']['value'] is not None for e in events),issuer_complete=sum(e['issuer_terms_complete'] for e in events)))


if __name__=='__main__':record()
