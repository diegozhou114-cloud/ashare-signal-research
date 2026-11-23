"""Bind implementation, approval and post-period capital movement evidence."""
from datetime import datetime, timezone
from decimal import Decimal
import subprocess
import sys

from pypdf import PdfReader

from run_cash_conservation_v139 import ROOT, read, sha, write
from verify_great_wall_cash_v148 import match


def verify(protocol):
    spec = read(protocol)
    assert (ROOT/protocol).read_bytes() == subprocess.check_output(
        ['git','show','HEAD:'+protocol], cwd=ROOT)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    originals = {}
    for packet in spec['packets']:
        plan, receipt = read(packet['protocol']), read(packet['receipt'])
        assert sha(packet['protocol']) == receipt['protocol_sha256']
        declared = {item['announcement_id']: item for item in plan['documents']}
        for row in receipt['results']:
            ident = row['announcement_id']
            meta = declared[ident]
            file = row['response']['file']
            assert row['ok'] and row['url'] == meta['url'] and sha(file) == row['response']['sha256']
            originals[ident] = dict(meta, file=file)
    archive = read(spec['archive'])
    legacy, = [r for r in archive if r['announcement_id']=='1225301653' and r['symbol']=='sh603090']
    assert legacy['download_ok'] and sha(legacy['file']) == legacy['sha256']
    originals[legacy['announcement_id']] = legacy
    events = []
    for case in spec['cases']:
        refs = {}

        def bind(label, role, page, pattern):
            ident = case[role]
            doc = originals[ident]
            assert doc['symbol'] == case['symbol']
            file = doc['file']
            source = PdfReader(ROOT/file).pages[page-1].extract_text()
            quote, found = match(source, pattern)
            refs[label] = dict(announcement_id=ident, source_file=file, source_sha256=sha(file), page=page, **quote)
            return found.groups()

        is_sz = case['symbol'].startswith('sz')
        for role in ('implementation','plan','vote'):
            bind(role+'_identity',role,1,r'证券代码[：:]'+case['symbol'][2:])
        year, month, day = (int(n) for n in case['record_date'].split('-'))
        ex_year, ex_month, ex_day = (int(n) for n in case['ex_date'].split('-'))
        assert year == ex_year
        capital = Decimal(case['basis_shares'])
        if is_sz:
            base, cash, total = bind('approved_scheme','plan',1,
                r'以总股本([\d,]+)股为基数，向全体股东每10股派发现金红利([\d.]+)元（含税），合计派发([\d,.]+)元')
            bind('approval','vote',3,r'5、审议通过了《公司2022年度利润分配方案》')
            bind('implemented_after_approval','implementation',1,
                r'2023年4月21日召开的2022年度股东大会审议通过了《2022年度利润分配方案》')
            bind('explicit_record_and_ex_date','implementation',2,
                rf'本次权益分派股权登记日为：{year}年{month}月{day}日，除权除息日为：{year}年{ex_month}月{ex_day}日')
            bind('conflicting_year','implementation',2,
                r'本次分派对象为：截止2022年5月23日下午深圳证券交易所收市后')
            bind('matching_application_end','implementation',2,
                r'申请日：2023年5月16日至登记日：2023年5月23日')
            bind('cash_payment','implementation',2,
                r'A股股东现金红利将于2023年5月24日通过股东托管证券公司')
            bind('individual_initial_payment','implementation',1,
                r'无限售流通股的个人股息红利税实行差别化税率征收，本公司暂不扣缴个人所得税')
            short, medium = bind('individual_tax_tiers','implementation',2,
                r'每10股补缴税款([\d.]+)元；持股1个月以上至1年（含1年）的，每10股补缴税款([\d.]+)元')
            executed_base, executed_cash = bind('implemented_terms','implementation',1,
                r'以公司现有总股本([\d,]+)股为基数，向全体股东每10股派([\d.]+)元人民币现金')
            bind('cash_paid_in_h1','capital',51,r'分配股利、利润或偿付利息支付的现金258,308,742\.00')
            gross=Decimal(cash)/10
            assert Decimal(executed_cash)/10 == gross
            assert (Decimal(short)/10,Decimal(medium)/10) == (gross*Decimal('.20'),gross*Decimal('.10'))
            assert Decimal(base.replace(',','')) == Decimal(executed_base.replace(',','')) == capital
        else:
            cash, = bind('proposed_cash','plan',1,r'A股每股派发现金红利([\d.]+)元（含税）')
            bind('approval','vote',case['vote_page'],
                rf'议案名称：关于{year-1}年度利润分配的议案审议结果：通过')
            bind('implemented_after_approval','implementation',1,
                rf'{year}年4月{case["meeting_day"]}日的{year-1}年年度股东(?:大会|会)审议通过')
            base, executed_cash, total = bind('implemented_terms','implementation',1,
                r'总股本([\d,]+)股为基数，每股派发现金红利([\d.]+)元（含税），共计派发现金红利([\d,]+)元')
            for page in (1,2):
                bind('a_share_calendar_'+str(page),'implementation',page,
                    rf'现金红利发放日Ａ股{year}/{month}/{day}－{year}/{ex_month}/{ex_day}{year}/{ex_month}/{ex_day}')
            net, = bind('individual_initial_payment','implementation',2,
                r'对个人持股1年以内（含1年）的暂不代扣代缴个人所得税，实际每股派发现金红利人民币([\d.]+)元')
            bind('individual_tax_tiers','implementation',2,
                r'实际税负为20%；持股期限在1个月以上至1年（含1年）的，暂减按50%计入应纳税所得额，实际税负为10%')
            bind('ordinary_payment','implementation',2,r'无限售条件流通股的红利委托中国结算上海分公司通过其资金清算系统')
            bind('no_structure_change','capital',case['structure_page'],
                 r'报告期内，公司股份总数及股本结构未发生变化。')
            gross=Decimal(cash)
            assert gross == Decimal(executed_cash) == Decimal(net)
            assert Decimal(base.replace(',','')) == capital
        assert gross == Decimal('.30') and gross*capital == Decimal(total.replace(',',''))
        first, last = bind('closed_share_capital_table','capital',case['capital_page'],
            r'期初余额本次变动增减（\+、[-一]）期末余额发行新股送股公积金转股其他小计股份总数'
            r'([\d,]+\.\d{2})([\d,]+\.\d{2})')
        assert Decimal(first.replace(',','')) == Decimal(last.replace(',','')) == capital
        bind('h1_period','capital',1,rf'{year}年半年度报告(?:{year}年08月)?$')
        capital_doc = originals[case['capital']]
        assert f'{year}-07-01' <= capital_doc['published_date'] and month <= 6
        release = originals[case['implementation']]
        record, ex = case['record_date'],case['ex_date']
        assert release['published_date'] <= record < ex
        event = dict(event_id='v189_'+case['symbol']+'_'+ex,symbol=case['symbol'],
            announcement_id=case['implementation'], announcement_date=release['published_date'],
            record_date=record,ex_date=ex,pay_date=ex,cash_per_share=str(gross),bonus_per_share='0',transfer_per_share='0',
            announced_net_cash_per_share=str(gross),announced_short_supplement_per_old_share=str(gross*Decimal('.20')),
            announced_medium_supplement_per_old_share=str(gross*Decimal('.10')),tax_regime='modern',
            market_scope='A_SHARE',investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',
            primary_verified=True,tax_conflict=False,source_file=release['file'],primary_sha256=sha(release['file']),
            retrospective_settlement_only=True,actual_cash_credit_verified=False,actual_tax_debit_verified=False,
            field_evidence=refs,capital_period_verified=f'{year}-01-01/{year}-06-30',
            rendered_page_sha256={p:sha(p) for p in case['reviewed_pages']})
        if is_sz:
            event['record_date_conflict_resolution'] = dict(
                conflicting_scope_year=2022,simulation_record_year=2023,
                basis='Dedicated record-date section, repeated application end, approval in 2023 and same distribution payment',
                issuer_correction_verified=False)
        events.append(event)
    output = ROOT/spec['output']
    output.parent.mkdir(parents=True,exist_ok=False)
    write(output,dict(status='PASS_THREE_ISSUER_CASH_TERMS_WITH_REVIEWED_CAPITAL_TABLES',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),
        accepted_events=events,qualified_win_rate=None))
    print(output,[(e['symbol'],e['record_date'],e['cash_per_share']) for e in events])


if __name__ == '__main__':
    verify(sys.argv[1])
