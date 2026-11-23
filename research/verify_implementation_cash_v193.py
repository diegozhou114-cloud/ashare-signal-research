"""Verify ordinary A-share cash payments from issuer implementation notices."""
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache

from pypdf import PdfReader

from run_cash_conservation_v139 import ROOT, read, sha, write
from verify_great_wall_cash_v148 import match

PROTOCOL = 'research/asr_v191_issuer_packet.json'
RECEIPT = 'reports_v3/asr_v191/issuer_packet_20261120/collection.json'
OUTPUT = 'reports_v3/asr_v193/issuer_cash_source_audit_20261120/source_verification.json'

CASES = [
    ('1225302040', '2026-05-18', '2026-05-19', 8, '0.032', '1,576,713,160', '50,454,821.12',
     r'50,454,821\.12元人民币（含税），不送红股，不以公积金转增股本'),
    ('1225322682', '2026-05-28', '2026-05-29', 19, '0.05', '1,146,009,460', '57,300,473.00',
     r'共派发现金红利57,300,473\.00元，不送红股，亦不以公积金转增股本。2、在分配方案披露至实施期间'),
    ('1225360864', '2026-06-16', '2026-06-17', 20, '0.03', '735,269,837', '22,058,095.11',
     r'共计派发现金红利22,058,095\.11元（含税），剩余未分配利润结转下年度分配。本次分配，不以资本公积转增股本、也不送红股'),
    ('1225333247', '2026-06-02', '2026-06-03', 7, '0.14', '458,344,161', '64,168,182.54',
     r'本次利润分配仅进行现金红利分配，不实施资本公积金转增股本等其它形式的分配方案'),
]


def run():
    plan, report = read(PROTOCOL), read(RECEIPT)
    assert report['protocol_sha256'] == sha(PROTOCOL)
    for name,digest in plan['frozen_sha256'].items():
        assert sha(name) == digest
    declared = {doc['announcement_id']:doc for doc in plan['documents']}
    paths = {}
    for row in report['results']:
        ident=row['announcement_id']
        path=row['response']['file']
        assert row['ok'] and row['url']==declared[ident]['url'] and sha(path)==row['response']['sha256']
        paths[ident]=path

    @lru_cache(maxsize=None)
    def text(ident,page):
        return PdfReader(ROOT/paths[ident]).pages[page-1].extract_text()

    events = []
    for ident,record,ex,meeting,amount,basis,total,composition in CASES:
        doc=declared[ident]
        symbol=doc['symbol']
        refs={}

        def bind(label,page,pattern,source=ident):
            span,result=match(text(source,page),pattern)
            refs[label]=dict(announcement_id=source, source_file=paths[source],source_sha256=sha(paths[source]),
                             page=page,**span)
            return result.groups()

        bind('issuer',1,r'证券代码[：:]'+symbol[2:])
        year,month,day=map(int,record.split('-'))
        _,ex_month,ex_day=map(int,ex.split('-'))
        gross=Decimal(amount)
        basis_int=int(basis.replace(',',''))
        assert Decimal(total.replace(',',''))==gross*basis_int
        if symbol.startswith('sz'):
            bind('cash_only',1,composition)
            bind('approved_distribution',1,
                 rf'方案已获于?2026年5月{meeting}日召开的(?:公司)?2025年(?:度|年度)股东会审议通过')
            cash_pattern=(rf'{basis}(?:\.00)?股为基数，向全体股东每10股派(?:现金)?'
                          r'([\d.]+)元(?:人民币现金)?（含税；扣税后')
            if ident=='1225360864':
                cash_pattern=r'本公司2025年年度权益分派方案为：以公司现有总股本'+cash_pattern
            cash,=bind('effective_cash',1 if ident=='1225360864' else 2,cash_pattern)
            assert Decimal(cash)/10==gross
            bind('record_date',2,rf'股权登记日为：{year}年{month}月{day}日')
            ex_page=3 if ident=='1225302040' else 2
            ex_pattern=rf'除权除息日为：{year}年{ex_month}月{ex_day}日'
            if ident=='1225302040':
                bind('ex_date_prefix',2,rf'除权除息日为：{year}年{ex_month}$')
                ex_pattern=rf'^月{ex_day}日'
            bind('ex_date',ex_page,ex_pattern)
            bind('initial_withholding',2,
                 r'无限售流通股的个人股息红利税实行差别化税率征收，本公司暂不扣缴个人所得税')
            short,medium=bind('tax',2,
                r'每10股补缴税款([\d.]+)元；持股1个月以上至1年（含1年）的，每10股补缴税款([\d.]+)元')
            assert Decimal(short)/10==gross*Decimal('.20') and Decimal(medium)/10==gross*Decimal('.10')
            if ident=='1225322682':
                bind('payment_prefix',2,rf'A股股东现金红利将于{year}$')
                bind('payment',3,rf'^年{ex_month}月{ex_day}日通过股东托管证券公司')
            else:
                pay_page=2 if ident=='1225360864' else 3
                bind('payment',pay_page,rf'A股股东现金红利将于{year}年{ex_month}月{ex_day}日通过股东托管证券公司')
        else:
            bind('cash_only',2,composition)
            bind('cash_only_legal_confirmation',5,
                 r'本次利润分配仅进行现金红利分配，不实施资本公积金转增股本等其他形式的分配方案','1225333242')
            bind('approved_distribution',1,rf'2026年5月{meeting}日的2025年年度股东会审议通过')
            cash,declared_total=bind('effective_cash',2,
                rf'即以{basis}股为基数，向全体股东每10股派发现金红利([\d.]+)元（含税），共计派发现金红利([\d,.]+)元')
            assert Decimal(cash)/10==gross and declared_total==total
            bind('a_share_calendar',1,
                 rf'现金红利发放日Ａ股{year}/{month}/{day}－{year}/{ex_month}/{ex_day}{year}/{ex_month}/{ex_day}')
            bind('tax',3,
                 r'实际税负为20%；持股期限在1个月以上至1年（含1年）的，暂减按50%计入应纳税所得额，实际税负为10%')
            net,=bind('initial_withholding',3,r'公司暂不扣缴个人所得税，每股派发现金红利([\d.]+)元')
            assert Decimal(net)==gross
        assert doc['published_date']<=record<ex
        events.append(dict(event_id='v193_'+symbol+'_'+ex,symbol=symbol,announcement_id=ident,
            announcement_date=doc['published_date'],record_date=record,ex_date=ex,pay_date=ex,
            cash_per_share=amount,bonus_per_share='0',transfer_per_share='0',
            announced_net_cash_per_share=amount,announced_short_supplement_per_old_share=str(gross*Decimal('.20')),
            announced_medium_supplement_per_old_share=str(gross*Decimal('.10')),market_scope='A_SHARE',
            investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',tax_regime='modern',tax_conflict=False,primary_verified=True,
            cash_basis_eligible_shares=basis_int,source_file=paths[ident],primary_sha256=sha(paths[ident]),
            field_evidence=refs,actual_cash_credit_verified=False,actual_tax_debit_verified=False,
            retrospective_settlement_only=True))
    target=ROOT/OUTPUT
    target.parent.mkdir(parents=True,exist_ok=False)
    write(target,dict(status='PASS_FOUR_ORDINARY_A_SHARE_CASH_IMPLEMENTATION_TERMS',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(PROTOCOL),collection_sha256=sha(RECEIPT),
        accepted_events=events,qualified_win_rate=None))
    print(target,[(e['symbol'],e['cash_per_share']) for e in events])


if __name__=='__main__':
    run()
