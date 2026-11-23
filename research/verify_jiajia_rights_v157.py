"""Rebuild the JiaJia transfer-only share composition and the simultaneous clocks."""
from datetime import datetime, timezone
from decimal import Decimal as D
import json
import subprocess
import sys

from pypdf import PdfReader

from verify_great_wall_cash_v148 import ROOT, match, read, sha


def run(protocol):
    spec=read(protocol)
    assert (ROOT/protocol).read_bytes()==subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)
    for name,digest in spec['frozen_sha256'].items():
        assert sha(name)==digest,name
    date_audit=read(spec['date_audit'])
    assert date_audit['status']=='PASS_V155_TWO_EXACT_PRIMARY_RECORD_DATES'
    date_fact,=[e for e in date_audit['verified_date_events'] if e['symbol']=='sz002650']
    source=date_fact['primary_source_file']
    assert sha(source)==date_fact['primary_source_sha256']
    pages=PdfReader(ROOT/source).pages
    text=[p.extract_text() or '' for p in pages]
    approval=next(r for r in read(spec['approval_collection'])['results'] if r['announcement_id']=='62472714')
    assert approval['ok'] and sha(approval['response']['file'])==approval['response']['sha256']
    decision=PdfReader(ROOT/approval['response']['file']).pages[1].extract_text()
    proof={}
    def verify(key,page,regex):
        parts,m=match(text[page-1],regex)
        proof[key]=dict(page=page,**parts)
        return m
    verify('plan',1,r'2012年年度权益分派方案已获2013年5月8日召开的2012年年度股东大会审议通过')
    decision_ref,_=match(decision,r'2012年度利润分配及资本公积金转增股本预案')
    base,cash=verify('cash',1,r'以公司现有总股本([0-9,]+)股为基数，向全体股东每10股派([0-9.]+)元人民币现金').groups()
    net,=verify('net_cash',1,r'先按每10股派([0-9.]+)元').groups()
    transfer,=verify('transfer',1,r'以资本公积金向全体股东每10股转增([0-9.]+)股').groups()
    short,medium=verify('tax_and_fifo',1,
        r'根据先进先出的原则，以投资者证券账户为单位计算持股期限，持股1个月（含1个月）以内，每10股补缴税款([0-9.]+)元；持股1个月以上至1年（含1年）的，每10股补缴税款([0-9.]+)元').groups()
    verify('scope',1,r'持有非股改、非新股限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收')
    verify('credit_clock',1,r'本次所送（转）股于2013年6月18日直接记入股东证券账户')
    verify('first_trading_clock',2,r'本次所送（转）的无限售流通股的起始交易日为2013年6月18日')
    verify('payment_clock',2,
        r'本公司此次委托中国结算深圳分公司代派的现金红利将于2013年6月18日通过股东托管证券公司（或其他托管机构）直接划入其资金账户')
    verify('table_header',2,r'本次变动前本次变动本次变动后数量（股）比例（%）增加（股）减少数量（股）比例（%）')
    before,added,after = verify('whole_issuer_totals',3,r'三、总股本([0-9,]+)100\.00([0-9,]+)—([0-9,]+)100\.00').groups()
    body_before,body_after=verify('scheme_amounts',1,r'分红前本公司总股本为([0-9,]+)股，分红后总股本增至([0-9,]+)股').groups()
    n=lambda x:int(x.replace(',',''))
    before,added,after=map(n,(before,added,after))
    assert before==n(base)==n(body_before) and after==n(body_after)
    cash,net,short,medium,transfer=(D(x)/10 for x in (cash,net,short,medium,transfer))
    assert before+added==after and before*transfer==added
    assert (net,short,medium)==(cash*D('.95'),cash*D('.15'),cash*D('.05'))
    assert date_fact['record_date']=='2013-06-17' and date_fact['ex_date']=='2013-06-18'
    event=dict(event_id='v157_sz002650_2013-06-18',symbol='sz002650',announcement_id='62566853',
        announcement_date=date_fact['primary_announcement_date'],record_date=date_fact['record_date'],ex_date=date_fact['ex_date'],
        pay_date='2013-06-18',credit_date='2013-06-18',first_trading_date='2013-06-18',cash_per_share=str(cash),
        announced_net_cash_per_share=str(net),announced_short_supplement_per_old_share=str(short),
        announced_medium_supplement_per_old_share=str(medium),bonus_per_share='0',transfer_per_share=str(transfer),
        tax_regime='legacy',investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',market_scope='A_SHARE',primary_verified=True,
        source_file=source,primary_sha256=sha(source),literal_mixed_coefficients=True,retrospective_settlement_only=True,
        actual_cash_credit_verified=False,actual_tax_debit_verified=False,individual_fractional_allocation_verified=False,
        new_share_tax_age_verified=False,full_PIT_certified=False,field_evidence=proof,
        approval_reference=dict(announcement_id='62472714',source_file=approval['response']['file'],page=2,**decision_ref),
        derived_zero_component=dict(component='bonus_per_share',value='0',literal_zero=False,
            before=before,added_by_transfer=added,after=after,residual_shares=after-before-added,
            scope='SAME_EVENT_SHARE_BASE_AND_COMPLETE_INCREASE_DECREASE_TABLE'))
    out=ROOT/spec['output']
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x') as stream:
        json.dump(dict(status='PASS_V157_JIAJIA_TRANSFER_AND_LEGACY_CASH_TERMS',verified_at=datetime.now(timezone.utc).isoformat(),
            protocol_sha256=sha(protocol),accepted_events=[event],visual_pages=3,qualified_win_rate=None),stream,
            ensure_ascii=False,indent=2,allow_nan=False)
        stream.write('\n')
    print('Verified',event['symbol'],event['credit_date'],event['cash_per_share'],event['transfer_per_share'])


if __name__=='__main__':
    run(sys.argv[1])
