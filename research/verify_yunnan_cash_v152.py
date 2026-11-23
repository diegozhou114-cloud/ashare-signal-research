"""Verify Yunnan Baiyao ordinary A-share payment and closed-period share movements."""
import json
from decimal import Decimal as D
from datetime import datetime, timezone
import subprocess
import sys

from pypdf import PdfReader

from verify_great_wall_cash_v148 import ROOT, match, read, sha


def run(protocol):
    spec = read(protocol)
    assert (ROOT/protocol).read_bytes() == subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)
    for path, digest in spec['frozen_sha256'].items():
        assert sha(path) == digest, path
    documents = spec['documents']
    for role in ('approval','period'):
        document = documents[role]
        receipt = read(document['collection'])
        assert receipt['protocol_sha256'] == sha(document['collection_protocol'])
        row, = [x for x in receipt['results'] if x['announcement_id']==document['announcement_id']]
        assert row['ok'] and row['response']['file']==document['file']
        assert row['response']['sha256']==sha(document['file'])
    implementation = documents['implementation']
    metadata, = [x for x in read(spec['implementation_metadata']) if x['announcement_id']==implementation['announcement_id']]
    assert metadata['symbol']=='sz000538' and metadata['published_date']=='2013-06-04'
    assert metadata['source_file']==implementation['file'] and metadata['source_sha256']==sha(implementation['file'])
    pages = {role:PdfReader(ROOT/doc['file']).pages for role,doc in documents.items()}
    refs = {}

    def bind(key, role, page, regex):
        reference, found = match(pages[role][page-1].extract_text() or '', regex)
        refs[key] = dict(role=role,announcement_id=documents[role]['announcement_id'],page=page,**reference)
        return found

    bind('security','implementation',1,r'股票代码：000538股票简称：云南白药')
    bind('approval_link','implementation',1,r'方案已获2013年4月18日召开的公司2012年度股东大会审议通过')
    bind('ordinary_holder','implementation',1,r'持有非股改、非新股限售股及无限售流通股的个人、证券投资基金股息红利税实行差别化税率征收')
    base,cash = bind('gross_cash','implementation',1,r'以公司现有总股本([0-9,]+)股为基数，向全体股东每10股派([0-9.]+)元人民币现金').groups()
    net, = bind('net_cash','implementation',1,r'先按每10股派([0-9.]+)元').groups()
    short,medium = bind('fifo_supplement','implementation',1,
        r'根据先进先出的原则，以投资者证券账户为单位计算持股期限，持股1个月（含1个月）以内，每10股补缴税款([0-9.]+)元；持股1个月以上至1年（含1年）的，每10股补缴税款([0-9.]+)元').groups()
    bind('record_ex','implementation',2,r'本次权益分派股权登记日为：2013年6月13日，除权除息日为：2013年6月14日')
    bind('payment','implementation',2,r'委托中国结算深圳分公司代派的现金红利将于2013年6月14日通过股东托管证券公司（或其它托管机构）直接划入其资金账户')
    a_base,a_cash,total = bind('shareholder_approved_scheme','approval',3,
        r'公司2012年度利润分配预案以2012年末总股本([0-9,]+)股为基数，向全体股东按每10股派发现金股利([0-9.]+)元（含税），共拟派发现金股利([0-9,.]+)元').groups()
    bind('table_columns','period',25,r'云南白药集团股份有限公司2013半年度报告全文25第六节股份变动及股东情况一、股份变动情况本次变动前本次变动增减（＋，－）本次变动后数量比例\(%\)发行新股送股公积金转股其他小计数量比例\(%\)')
    counts = bind('closed_capital_movements','period',25,
        r'一、有限售条件股份([0-9,]+)0%([0-9,]+)0%5、高管股份[0-9,]+0%[0-9,]+0%二、无限售条件股份([0-9,]+)100%([0-9,]+)100%1、人民币普通股[0-9,]+100%[0-9,]+100%三、股份总数([0-9,]+)100%([0-9,]+)100%股份变动的原因□适用√不适用').groups()
    booked_total, = bind('financial_payable','period',98,r'应付普通股股利([0-9,.]+)期末未分配利润').groups()
    limited0,limited1,liquid0,liquid1,total0,total1 = [int(x.replace(',','')) for x in counts]
    assert (limited0,liquid0,total0)==(limited1,liquid1,total1)
    assert limited0+liquid0==total0==int(base.replace(',',''))==int(a_base.replace(',',''))
    gross,net,short,medium = (D(x)/10 for x in (cash,net,short,medium))
    assert gross == D(a_cash)/10 and gross*total0 == D(total.replace(',','')) == D(booked_total.replace(',',''))
    assert (net,short,medium)==(gross*D('.95'),gross*D('.15'),gross*D('.05'))
    event = dict(event_id='v152_sz000538_2013-06-14',symbol='sz000538',announcement_id='62552690',
        announcement_date='2013-06-04',record_date='2013-06-13',ex_date='2013-06-14',pay_date='2013-06-14',
        cash_per_share=str(gross),announced_net_cash_per_share=str(net),announced_short_supplement_per_old_share=str(short),
        announced_medium_supplement_per_old_share=str(medium),bonus_per_share='0',transfer_per_share='0',tax_regime='legacy',
        investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',market_scope='A_SHARE',primary_verified=True,tax_conflict=False,
        source_file=implementation['file'],primary_sha256=sha(implementation['file']),complete_evidence_latest_publication='2013-08-22',
        retrospective_settlement_only=True,literal_zero_components=False,share_credit_clock_applicable=False,
        new_share_trading_clock_applicable=False,actual_cash_credit_verified=False,actual_tax_debit_verified=False,
        individual_fractional_allocation_verified=False,new_share_tax_age_verified=False,full_PIT_certified=False,
        original_signal_pit_available=False,field_evidence=refs,
        capital_proof=dict(source_file=documents['period']['file'],source_sha256=sha(documents['period']['file']),
            financial_report_publication='2013-08-22',period_start='2013-01-01',period_end='2013-06-30',
            total_before=total0,total_after=total1,zero_method='COMPLETE_SHARE_MOVEMENT_DISCLOSURE_NO_CHANGE_EXPLICITLY_NOT_APPLICABLE',
            blank_alone_proves_zero=False))
    assert event['capital_proof']['period_start'] <= event['record_date'] < event['pay_date'] <= event['capital_proof']['period_end']
    target=ROOT/spec['output']
    target.parent.mkdir(parents=True,exist_ok=False)
    with target.open('x') as stream:
        json.dump(dict(status='PASS_V152_YUNNAN_NO_SHARE_CHANGE_AND_APPROVED_CASH_TERMS',
            verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),accepted_events=[event],
            source_documents=documents,reviewed_pages=spec['reviewed_pages'],qualified_win_rate=None),
            stream,ensure_ascii=False,indent=2,allow_nan=False)
        stream.write('\n')
    print('Verified ordinary A-share cash',event['symbol'],event['cash_per_share'],event['pay_date'])


if __name__=='__main__':
    run(sys.argv[1])
