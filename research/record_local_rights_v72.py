"""Manual full-page issuer transcription; missing components never become zeros."""
from datetime import datetime,timezone
from decimal import Decimal
import csv
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def run():
    protocol='research/asr_v72_local_rights_source_review.json'
    spec=json.loads((ROOT/protocol).read_text())
    manifest=json.loads((ROOT/spec['page_manifest']).read_text())
    pages={(p['announcement_id'],p['page']):p for p in manifest['pages']}
    claims=[]

    def q(label,ident,page,start,end=None):
        source=pages[(ident,page)];text=(ROOT/source['text_file']).read_text()
        assert text.count(start)==1,(label,start)
        first=text.index(start);last=text.index(end,first)+len(end) if end else len(text)
        claim=dict(claim_id=label,announcement_id=ident,page=page,start=first,end=last,quote=text[first:last],
            source_file=source['source_file'],source_sha256=source['source_sha256'],
            text_file=source['text_file'],text_sha256=source['text_sha256'],image_file=source['image_file'],image_sha256=source['image_sha256'])
        claims.append(claim);return label

    def number(value,proof,literal=None,unit='1',method='LITERAL_PER_SHARE'):
        if literal is not None:assert Decimal(literal)/Decimal(unit)==Decimal(value)
        return dict(value=value,method=method,source_literal=literal,unit_shares=unit,proofs=[proof])

    def announced_date(value,proof,literal):
        return dict(value=value,method='EXPLICIT_ANNOUNCED_DATE',source_literal=literal,proofs=[proof])

    def unknown(reason,proofs=None):
        return dict(value=None,method='UNKNOWN_NOT_INFERRED',reason=reason,proofs=proofs or [])

    a=q('tiandi_amount_dates','1200106429',1,'重要内容提示：','一、通过分配、转增股本方案的股东大会届次和时间')
    b=q('tiandi_no_transfer','1200106429',2,'(三) 本次分配','三、实施日期')
    c=q('tiandi_tax','1200106429',2,'对自然人股东和证券投资基金的现金红利','对合格境外投资者（QFII）的现金红利')
    d=q('yuheng_scheme_tax','1200010523',1,'本公司2013 年年度权益分派方案为：','二、权益登记日与除权除息日')
    e=q('yuheng_dates','1200010523',1,'本次权益分派权益登记日为：','三、权益分派对象')
    f=q('yuheng_payment','1200010523',2,'1、本公司此次委托中国结算深圳分公司代派的现金红利','2、以下A 股股东的现金红利由本公司自行派发：')
    g=q('shouhang_scheme_tax','1200889742',1,'本公司2014 年年度权益分派方案为：','分红前本公司总股本')
    h=q('shouhang_final_dates','1200889742',1,'本次权益分派股权登记日为：','月30 日。')
    i=q('shouhang_credit_rounding','1200889742',2,'1、本次所送（转）股于','2本公司此次委托')
    j=q('shouhang_cash_payment','1200889742',2,'2本公司此次委托中国结算深圳分公司代派的现金红利','3、以下A 股股东的现金红利')
    k=q('shouhang_listing','1200889742',2,'五、本次所送（转）的无限售流通股的起始交易日','六、股份变动情况表。')
    l=q('shouhang_zero_bonus_table','1200889742',2,'六、股份变动情况表。')
    m=q('jianfa_cash','1201293966',2,'（三）分配方案：','（四）扣税说明：')
    n=q('jianfa_dates','1201293966',3,'三、实施日期：','四、分派对象')
    o=q('jianfa_tax','1201293966',2,'1、对于持有公司股份的个人股东和证券投资基金','2、对于持有本公司股票的合格境外机构投资者')
    p=q('snowman_scheme_zero','1201630303',1,'本公司 2015 年半年度权益分派的方案为：','三、股权登记日与除权日')
    r=q('snowman_dates','1201630303',1,'本次权益分派股权登记日为：','四、权益分派对象')
    s=q('snowman_credit_rounding','1201630303',2,'本次转增股份将于','六、本次所转增股份')
    t=q('snowman_listing','1201630303',2,'六、本次所转增股份的无限售流通股的起始交易日','七、股份变动情况表')
    u=q('lugang_amounts_dates','1202351389',1,'● 每股派发现金红利','一、通过利润分配及资本公积金转增股本方案的股东大会届次和日期')
    v=q('lugang_scheme','1202351389',2,'3、利润分配及资本公积金转增股本方案：','4、扣税说明：')
    w=q('lugang_tax','1202351389',2,'（1）对于持有公司无限售条件股份的个人股东及证券投资基金','(2)对于持有公司限售条件股份的自然人股东')
    x=q('lugang_premium_exempt','1202351389',3,'(6)本次转增的资本公积金的来源','三、相关日期')
    y=q('lugang_undated_credit','1202351389',4,'2、资本公积金转增股本','六、股本结构变化（单位：股）')
    z=q('lugang_table_anomaly','1202351389',4,'六、股本结构变化（单位：股）')
    old_dates=q('shouhang_superseded_dates','1200831188',1,'本次权益分派股权登记日为：','三、权益分派对象')
    correction=q('shouhang_date_correction','1200870751',1,'公司研究确定','公司董事会就上述更正事项')

    records={}
    def add(index,source_id,record,ex,cash,bonus,transfer,pay,credit,listing,tax,notes):
        records[index]=dict(primary_document_id=source_id,fields=dict(record_date=record,ex_date=ex,
            cash_per_share=cash,bonus_per_share=bonus,transfer_per_share=transfer,cash_pay_date_announced=pay,
            share_credit_date_announced=credit,first_trading_date_announced=listing),tax_observations=tax,
            notes=notes,issuer_cash_component_verified=True,full_component_vector_verified=all(f['value']is not None for f in [cash,bonus,transfer]),
            actual_cash_credit_verified=False,actual_share_credit_verified=False,new_share_tax_age_verified=False,
            complete_event_rights_verified=False,account_replay_eligible=False,source_review_state='FULL_LOCAL_DOCUMENT_REVIEW_WITH_FIELD_LEVEL_UNKNOWN_VALUES')
    no_bonus=unknown('No explicit stock-bonus zero certified from the reviewed implementation wording')
    no_transfer=unknown('No explicit capital-transfer zero certified from the reviewed implementation wording')
    no_shares=unknown('No new-share event certified; do not substitute a cash payment date')
    add(2,'1200106429',announced_date('2014-08-15',a,'2014 年8 月15 日'),announced_date('2014-08-18',a,'2014 年8 月18 日'),
        number('0.10',a,'0.10'),no_bonus,number('0',b,method='EXPLICIT_NEGATIVE'),
        announced_date('2014-08-18',a,'2014 年8 月18 日'),no_shares,no_shares,
        dict(announced_initial_net_cash_per_share=number('0.095',a,'0.095'),issuer_tax_text_proofs=[c],
             investor_scope='Natural persons and securities funds per source; account eligibility not checked'),
        ['Cash and explicit no-capital-transfer clause certified; no stock-bonus zero inferred.','PDF signature2014-08-07 differs from archive publication metadata2014-08-08; no intraday PIT claim.'])
    add(3,'1200010523',announced_date('2014-07-03',e,'2014 年7 月3 日'),announced_date('2014-07-04',e,'2014 年7\n月4 日'),
        number('0.10',d,'1.00','10','PER10_DIVISION'),no_bonus,no_transfer,
        announced_date('2014-07-04',f,'2014 年7 月4\n日'),no_shares,no_shares,
        dict(announced_initial_net_cash_per_share=number('0.095',d,'0.95','10','PER10_DIVISION'),
             announced_short_supplement_per_old_share=number('0.015',d,'0.15','10','PER10_DIVISION'),
             announced_medium_supplement_per_old_share=number('0.005',d,'0.05','10','PER10_DIVISION'),issuer_tax_text_proofs=[d]),
        ['Prior v21 zero components remain in the old record; this review does not certify zeros merely because the implementation describes cash.'])
    add(5,'1200889742',announced_date('2015-04-29',h,'2015 年4 月29 日'),announced_date('2015-04-30',h,'2015 年4\n月30 日'),
        number('0.160000',g,'1.600000','10','PER10_DIVISION'),number('0',l,'0','1','TABLE_ZERO_VISUALLY_CONFIRMED'),
        number('1.500000',g,'15.000000','10','PER10_DIVISION'),announced_date('2015-04-30',j,'2015年4月30日'),
        announced_date('2015-04-30',i,'2015年4月30日'),announced_date('2015-04-30',k,'2015 年4 月30 日'),
        dict(announced_initial_net_cash_per_share=number('0.152000',g,'1.520000','10','PER10_DIVISION'),
             announced_short_supplement_per_old_share=number('0.024000',g,'0.240000','10','PER10_DIVISION'),
             announced_medium_supplement_per_old_share=number('0.008000',g,'0.080000','10','PER10_DIVISION'),
             capital_transfer_tax_exempt=None,capital_transfer_tax_reason='Capital-reserve wording alone does not identify premium source or independent exemption',issuer_tax_text_proofs=[g]),
        ['Use final2015-04-29/30 dates; retain superseded2015-04-20/21 arrangement and correction.','Bonus zero is explicit in the total-row stock-bonus column,verified visually.','Fractional shares are allocated by remainder ordering with random ties; do not floor an account position.','Both versions show different restricted/unrestricted totals; preserve originals rather than recast the whole correction as dates-only.'])
    add(6,'1201293966',announced_date('2015-07-22',n,'2015 年7 月22 日'),announced_date('2015-07-23',n,'2015 年7 月23 日'),
        number('0.20',m,'2.00','10','PER10_DIVISION'),no_bonus,no_transfer,
        announced_date('2015-07-23',n,'2015 年7 月23 日'),no_shares,no_shares,
        dict(announced_initial_net_cash_per_share=number('0.19',o,'0.19'),issuer_tax_text_proofs=[o]),
        ['2014 fiscal-year final distribution occurs in2015; not a2016 dividend despite the later observed quote.','No zero bonus/transfer values inferred from cash-only wording.'])
    add(9,'1201630303',announced_date('2015-09-30',r,'2015年9月30日'),announced_date('2015-10-08',r,'2015年10月8日'),
        number('0',p,method='EXPLICIT_NEGATIVE'),number('0',p,method='EXPLICIT_NEGATIVE'),
        number('2',p,'20','10','PER10_DIVISION'),unknown('Not applicable to the explicitly non-cash distribution',[p]),
        announced_date('2015-10-08',s,'2015 年 10 月 8 日'),announced_date('2015-10-08',t,'2015 年 10 月 8 日'),
        dict(capital_transfer_tax_exempt=None,capital_transfer_tax_reason='Capital premium source and independent exemption not certified'),
        ['Explicitly no cash and no stock bonus; transfer20 per10 shares.','Source-announced credit/listing dates do not prove this account received shares.','Remainder ordering and random ties apply; exact account allocation unknown.'])
    add(10,'1202351389',announced_date('2016-06-07',u,'2016 年 6 月7 日'),announced_date('2016-06-08',u,'2016 年6 月 8 日'),
        number('0.1',u,'0.1'),no_bonus,number('1',v,'10','10','PER10_DIVISION'),
        announced_date('2016-06-08',u,'2016 年 6 月8 日'),unknown('Source describes direct credit without an exact date',[y]),
        announced_date('2016-06-13',u,'2016 年 6 月13 日'),
        dict(announced_initial_net_cash_per_share=number('0.1',w,'0.1'),capital_transfer_tax_exempt=True,
             capital_transfer_tax_proofs=[x],issuer_tax_text_proofs=[w]),
        ['Listing2016-06-13 is not a certified credit date.','Table prints domestic-natural-person restricted shares940,050,057 but restricted total95,656,348; preserve anomaly and do not derive account allocation.','Stock-bonus column is blank,not a certified zero.'])
    with (ROOT/spec['all_candidates']).open()as handle:targets=list(csv.DictReader(handle))
    events=[]
    for index,target in enumerate(targets):
        event=dict(target_index=index,**target)
        event.update(actual_entitlement_verified=False,identity_continuity_verified=False,original_signal_pit_recertified=False)
        event.update(records.get(index,dict(source_review_state='NO_MATCHING_LOCAL_REVIEWED_SOURCE',fields={},
            issuer_cash_component_verified=False,full_component_vector_verified=False,complete_event_rights_verified=False,
            actual_cash_credit_verified=False,actual_share_credit_verified=False,new_share_tax_age_verified=False,account_replay_eligible=False)))
        events.append(event)
    review=dict(phase=spec['phase'],reviewed_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),
        page_manifest_sha256=sha(spec['page_manifest']),reviewer='Same Codex agent; full page text and rendered images inspected',
        documents_text_and_visually_reviewed=8,full_pages_text_and_visually_reviewed=23,
        visual_pages=[dict(announcement_id=p['announcement_id'],page=p['page'],image_file=p['image_file'],image_sha256=p['image_sha256'],visual_reviewed=True)for p in manifest['pages']],
        claims=claims,events=events,correction_chain=dict(symbol='sz002665',old_document='1200831188',date_correction='1200870751',
            final_document='1200889742',old_record_date='2015-04-20',old_ex_date='2015-04-21',final_record_date='2015-04-29',final_ex_date='2015-04-30',
            proofs=[old_dates,correction,h],old_documents_retained=True),
        source_anomalies=[dict(symbol='sh601599',proof=z,description='Restricted-share natural-person row exceeds the printed restricted total; account allocation not inferred')],
        new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,qualified_win_rate=None,whole_history_net_metrics=None)
    out=ROOT/'reports_v3/asr_v72/source_review.json'
    with out.open('x')as handle:json.dump(review,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')
    print(json.dumps(dict(events=len(events),reviewed_events=len(records),claims=len(claims),pages=23),ensure_ascii=False))


if __name__=='__main__':run()
