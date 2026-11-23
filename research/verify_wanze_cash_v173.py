"""Verify Wanze's agreed implementation and ordinary individual cash terms."""
from datetime import datetime, timezone
from decimal import Decimal
import json
import subprocess
import sys

from pypdf import PdfReader

from verify_great_wall_cash_v148 import ROOT, match, read, sha


def run(protocol):
    spec = read(protocol)
    if (ROOT / protocol).read_bytes() != subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered Wanze cash audit')
    for name, digest in spec['frozen_sha256'].items():
        if sha(name) != digest:
            raise ValueError('Changed original evidence: '+name)
    date_source = read(spec['date_source'])
    assert date_source['status']=='PASS_V171_SIX_EXACT_ARCHIVED_RECORD_DATES'
    action, = [e for e in date_source['verified_date_events'] if e['symbol']=='sz000534']
    original = action['primary_source_file']
    assert sha(original)==action['primary_source_sha256']
    assert action['primary_announcement_id']=='1217597956'
    pdf = PdfReader(ROOT/original)
    pages = [p.extract_text() or '' for p in pdf.pages]
    refs = {}

    def bind(field, page, pattern):
        span,result = match(pages[page-1],pattern)
        refs[field] = dict(page=page,**span)
        return result

    proposed, = bind('approved_zero_share_components',1,
        r'每10股分派现金红利([\d.]+)元（含税），不送红股，不进行公积金转增股本').groups()
    bind('same_approved_plan',2,r'本次实施的分配方案与股东大会审议通过的分配方案一致')
    count, actual = bind('implemented_cash',2,
        r'以公司现有总股本剔除已回购股份0股后的([\d,]+)股为基数，向全体股东每10股派([\d.]+)元人民币现金').groups()
    bind('individual_no_initial_withholding',2,
        r'持有首发后限售股、股权激励限售股及无限售流通股的个人股息红利税实行差别化税率征收，本公司暂不扣缴个人所得税')
    short, medium = bind('fifo_supplements',2,
        r'根据先进先出的原则，以投资者证券账户为单位计算持股期限，持股1个月（含1个月）以内，每10股补缴税款([\d.]+)元；持股1个月以上至1年（含1年）的，每10股补缴税款([\d.]+)元').groups()
    bind('cash_payment',3,
        r'委托中国结算深圳分公司代派的A股股东现金红利将于2023年8月29日通过股东托管证券公司（或其他托管机构）直接划入其资金账户')
    cash,short,medium = (Decimal(x)/10 for x in (actual,short,medium))
    assert cash == Decimal(proposed)/10 > 0
    assert (short,medium)==(cash*Decimal('.20'),cash*Decimal('.10'))
    assert action['record_date']=='2023-08-28' and action['ex_date']=='2023-08-29'
    event = dict(event_id='v173_sz000534_2023-08-29',symbol='sz000534',announcement_id='1217597956',
        announcement_date=action['primary_announcement_date'],record_date=action['record_date'],ex_date=action['ex_date'],
        pay_date='2023-08-29',cash_per_share=str(cash),announced_net_cash_per_share=str(cash),
        announced_short_supplement_per_old_share=str(short),announced_medium_supplement_per_old_share=str(medium),
        bonus_per_share='0',transfer_per_share='0',tax_regime='modern',market_scope='A_SHARE',
        investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',primary_verified=True,tax_conflict=False,
        source_file=original,primary_sha256=sha(original),approved_basis_shares=int(count.replace(',','')),
        literal_zero_components=True,actual_cash_credit_verified=False,actual_tax_debit_verified=False,
        full_PIT_certified=False,original_signal_pit_available=False,retrospective_settlement_only=True,
        share_credit_clock_applicable=False,new_share_trading_clock_applicable=False,field_evidence=refs)
    target=ROOT/spec['output']
    target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x') as out:
        json.dump(dict(status='PASS_V173_WANZE_APPROVED_LITERAL_ZERO_AND_MODERN_CASH',verified_at=datetime.now(timezone.utc).isoformat(),
             protocol_sha256=sha(protocol),accepted_events=[event],qualified_win_rate=None),out,ensure_ascii=False,indent=2,allow_nan=False)
        out.write('\n')
    print('Verified modern cash',event['symbol'],event['cash_per_share'])


if __name__=='__main__':
    run(sys.argv[1])
