"""Verify the Xingfa cash action against the corrected H1 equity disclosures."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import subprocess
import sys

from pypdf import PdfReader

from verify_great_wall_cash_v148 import ROOT, match, read, sha


def run(protocol):
    spec = read(protocol)
    assert (ROOT/protocol).read_bytes() == subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)
    for name,digest in spec['frozen_sha256'].items():
        assert sha(name)==digest,name
    date, = [r for r in read(spec['date_audit'])['verified_date_events'] if r['symbol']=='sh600141']
    implementation = date['primary_source_file']
    assert sha(implementation)==date['primary_source_sha256']
    receipt=read(spec['collection'])
    assert receipt['protocol_sha256']==sha(spec['collection_protocol'])
    papers={}
    for role, aid in [('approval','62404521'),('equity','62874553')]:
        row,=[r for r in receipt['results'] if r['announcement_id']==aid]
        assert row['ok'] and sha(row['response']['file'])==row['response']['sha256']
        papers[role]=row['response']['file']
    papers['implementation']=implementation
    sources={k:PdfReader(ROOT/v).pages for k,v in papers.items()}
    fields={}
    def bind(name,role,page,pattern):
        ref,found=match(sources[role][page-1].extract_text() or '',pattern)
        fields[name]=dict(role=role,page=page,**ref)
        return found
    bind('adopted','approval',2,r'7、审议通过了关于2012年度利润分配预案的议案')
    count,gross_sum=bind('cash_and_base','implementation',1,
        r'总股本([0-9]+)股为基数，向股权登记日在册的全体股东每10股派发现金3元（含税），共计分配([.0-9]+)元').groups()
    bind('ordinary_legacy','implementation',2,r'对于持有公司股份的个人股东（包括证券投资基金）')
    bind('tax','implementation',2,r'先按5%税率代扣个人所得税，每股扣税后派发现金红利0\.285元')
    bind('tax_tiers','implementation',2,r'实际税负为20%；持股期限在1个月以上至1年（含1年）的，暂减按50%计入应纳税所得额，实际税负为10%；持股期限超过1年的，暂减按25%计入应纳税所得额，实际税负为5%')
    bind('schedule','implementation',3,r'除息日：2013年6月18日红利发放日：2013年6月21日')
    bind('capital_period','equity',20,r'股份变动情况表1、股份变动情况表报告期内，公司股份总数及股本结构未发生变化。')
    bind('transfer_between_classes','equity',81,r'有限售条件股份合计75,594,627-5,684,627-5,684,62769,910,000二、无限售条件股份1、人民币普通股359,795,4005,684,6275,684,627365,480,027')
    cap, = bind('capital_total','equity',81,r'股份总额(435,390,027)435,390,027').groups()
    debit, = bind('distribution','equity',38,r'3．对所有者（或股东）的分配-([.0-9,]+)-130,617,008\.10').groups()
    bind('cash_without_stock_dividend','equity',82,
         r'本年分配现金股利数130,617,008\.10本年分配股票股利数其他减少')
    assert int(count)==int(cap.replace(',',''))
    assert Decimal(gross_sum)==Decimal(debit.replace(',',''))==Decimal('.30')*int(count)
    assert date['record_date']=='2013-06-17' and date['ex_date']=='2013-06-18'
    tax=read(spec['tax'])
    rule=tax['csdc_daily_net_rule']
    assert 'FIFO' in rule['rule'] and sha(rule['file'])==rule['sha256']
    event=dict(event_id='v167_sh600141_2013-06-18',symbol='sh600141',announcement_id='62566656',
        announcement_date='2013-06-07',record_date=date['record_date'],ex_date=date['ex_date'],pay_date='2013-06-21',
        cash_per_share='.30',announced_net_cash_per_share='.285',announced_short_supplement_per_old_share='.045',
        announced_medium_supplement_per_old_share='.015',bonus_per_share='0',transfer_per_share='0',tax_regime='legacy',
        investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',market_scope='A_SHARE',tax_conflict=False,primary_verified=True,
        source_file=implementation,primary_sha256=sha(implementation),complete_evidence_latest_publication='2013-07-27',
        field_evidence=fields,capital_proof=dict(source_file=papers['equity'],source_sha256=sha(papers['equity']),
            total_before=int(count),total_after=int(count),restricted_reclassified=5684627,unrestricted_reclassified=5684627,
            net_new_shares=0,method='CLOSED_CAPITAL_PERIOD_WITH_ALL_CLASS_TRANSFERS_RECONCILED'),
        actual_cash_credit_verified=False,actual_tax_debit_verified=False,full_PIT_certified=False,
        original_signal_pit_available=False,retrospective_settlement_only=True)
    target=ROOT/spec['output']
    target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x') as f:
        json.dump(dict(status='PASS_V167_XINGFA_CLOSED_CAPITAL_AND_APPROVED_CASH',verified_at=datetime.now(timezone.utc).isoformat(),
            protocol_sha256=sha(protocol),accepted_events=[event],qualified_win_rate=None), f, ensure_ascii=False,indent=2,allow_nan=False)
        f.write('\n')
    print('Verified Xingfa',event['record_date'],event['cash_per_share'],event['pay_date'])


if __name__=='__main__':
    run(sys.argv[1])
