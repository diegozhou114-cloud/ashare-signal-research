"""Derive pure cash from the issuer's closed 2013 H1 capital movement table."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import re
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def sha(name):
    return hashlib.sha256((ROOT/name).read_bytes()).hexdigest()


def read(name):
    return json.loads((ROOT/name).read_bytes())


def match(page, pattern):
    # Bind the original offsets while allowing PDF line wraps in Chinese text.
    offsets = [n for n,c in enumerate(page) if not c.isspace()]
    text = ''.join(page[i] for i in offsets)
    found = list(re.finditer(pattern,text))
    if len(found) != 1:
        raise ValueError('Original wording is missing or ambiguous: '+pattern)
    m = found[0]
    start,end = offsets[m.start()],offsets[m.end()-1]+1
    return dict(start=start,end=end,quote=page[start:end]),m


def run(protocol):
    raw = (ROOT/protocol).read_bytes()
    if raw != subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered issuer evidence')
    spec = json.loads(raw)
    for name, digest in spec['frozen_sha256'].items():
        if sha(name) != digest:
            raise ValueError('Changed evidence: '+name)
    collection = read(spec['collection'])
    assert collection['protocol_sha256'] == sha(spec['collection_protocol'])
    source, = [r for r in collection['results'] if r['announcement_id']=='62978324']
    assert source['ok'] and source['response']['file'] == spec['financial_report']
    assert source['response']['sha256'] == sha(spec['financial_report'])
    implementation, = [r for r in read(spec['original_documents']) if r['announcement_id']=='62503197']
    assert implementation['symbol']=='sh601633' and implementation['source_file']==spec['implementation']
    assert implementation['source_sha256']==sha(spec['implementation'])
    reports = {'62503197':spec['implementation'],'62978324':spec['financial_report']}
    pdf = {aid:PdfReader(ROOT/p) for aid,p in reports.items()}
    bindings = {}

    def check(name, aid, number, pattern):
        reference,m = match(pdf[aid].pages[number-1].extract_text() or '',pattern)
        bindings[name] = dict(announcement_id=aid,page=number,**reference)
        return m

    impl, fin = '62503197','62978324'
    check('issuer_and_scope',impl,1,r'证券代码：601633证券简称：长城汽车公告编号：2013-015长城汽车股份有限公司2012年度A股利润分配实施公告')
    check('record_date',impl,1,r'A股股权登记日：2013年5月23日')
    check('ex_date',impl,1,r'除息日：2013年5月24日')
    check('pay_date',impl,3,r'现金红利发放日：2013年5月30日')
    check('payment_scope',impl,3,r'无限售条件A股股东的现金红利，公司委托中国证券登记结算有限责任公司上海分公司')
    base, gross, declared = check('implementation_scheme',impl,1,
        r'总股本([\d,]+)股为基数，向全体股东派发2012年度末期红利，每股派发现金红利人民币([.\d]+)元（含税），共计人民币([.\d,]+)元').groups()
    initial, net = check('initial_tax',impl,2,r'公司暂按(\d+)%的税负代扣所得税后进行发放，实际派发现金红利为每股([.\d]+)元').groups()
    short, medium, long = check('tax_tiers',impl,2,
        r'在1个月以内（含1个月）的，实际税负为(\d+)%；持股期限在1个月以上至1年（含1年）的，实际税负为(\d+)%；持股期限超过1年的，实际税负为(\d+)%').groups()
    check('financial_scope',fin,70,r'长城汽车股份有限公司财务报表附注2013年1月1日至6月30日止期间-68-\(六\)合并财务报表项目注释-续28、股本')
    check('capital_header',fin,70,r'每股面值人民币1\.00元，股份种类及其结构如下：人民币元项目期初数本期变动期末数发行新股送股公积金转股其他小计')
    # Anchor to the 2013 section, so an identical 2012 disclosure cannot be substituted.
    section = check('capital_movements',fin,70,
        r'2013年1月1日至6月30日止期间\(未经审计\)：'
        r'发起人股份([\d,.]+)(-----)([\d,.]+)'
        r'已流通股份境外上市外资股([\d,.]+)(-----)([\d,.]+)'
        r'已流通股份境内上市人民币普通股([\d,.]+)(-----)([\d,.]+)'
        r'股份总数([\d,.]+)(-----)([\d,.]+)2012年1月1日至6月30日止期间')
    approved = check('approved_cash_in_same_period',fin,72,
        r'2013年5月10日，本公司2012年年度股东大会审议并通过《关于2012年度利润分配方案的议案》，'
        r'2012年度按总股份([\d,.]+)股\(每股面值人民币1元\)为基数，向全体股东每股派现金人民币([.\d]+)元\(含税\)，'
        r'共计宣派现金股利人民币([\d,.]+)元')
    scale = lambda value: D(value.replace(',',''))
    base,gross,declared = map(scale,(base,gross,declared))
    assert tuple(map(scale,approved.groups())) == (base,gross,declared)
    assert base*gross==declared and (initial,short,medium,long)==('5','20','10','5')
    assert scale(net)==gross*D('.95')
    start_numbers,end_numbers = [scale(section[i]) for i in (1,4,7,10)],[scale(section[i]) for i in (3,6,9,12)]
    assert start_numbers==end_numbers and sum(start_numbers[:3])==start_numbers[-1]==base
    # The full dated movement composition and class totals jointly prove zero.
    # Individual dashes or equal endpoint totals alone do not qualify.
    tax = read(spec['tax_evidence'])
    rule, = [r for r in tax['rules'] if r['name']=='mof85']
    assert sha(rule['source']['file']) == rule['source']['sha256']
    assert sha(tax['csdc_daily_net_rule']['file']) == tax['csdc_daily_net_rule']['sha256']
    assert 'FIFO' in tax['csdc_daily_net_rule']['rule']
    event = dict(event_id='v148_sh601633_2013-05-24',symbol='sh601633',announcement_id=impl,announcement_date='2013-05-18',
        record_date='2013-05-23',ex_date='2013-05-24',pay_date='2013-05-30',cash_per_share=str(gross),
        announced_net_cash_per_share=net,announced_short_supplement_per_old_share=str(gross*D('.15')),
        announced_medium_supplement_per_old_share=str(gross*D('.05')),bonus_per_share='0',transfer_per_share='0',
        tax_regime='legacy',investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',market_scope='A_SHARE',
        primary_verified=True,tax_conflict=False,source_file=spec['implementation'],primary_sha256=sha(spec['implementation']),
        complete_evidence_latest_publication='2013-08-23',retrospective_settlement_only=True,
        literal_zero_components=False,share_credit_clock_applicable=False,new_share_trading_clock_applicable=False,
        actual_cash_credit_verified=False,actual_tax_debit_verified=False,individual_fractional_allocation_verified=False,
        new_share_tax_age_verified=False,full_PIT_certified=False,original_signal_pit_available=False,field_evidence=bindings,
        capital_proof=dict(source_file=spec['financial_report'],source_sha256=sha(spec['financial_report']),
            financial_report_publication='2013-08-23',period_start='2013-01-01',period_end='2013-06-30',
            totals=[int(v) for v in start_numbers],zero_method='CLOSED_PERIOD_COMPLETE_SHARE_MOVEMENT_TABLE',
            dash_alone_proves_zero=False))
    assert event['capital_proof']['period_start'] <= event['record_date'] < event['ex_date'] <= event['pay_date'] <= event['capital_proof']['period_end']
    assert event['complete_evidence_latest_publication'] > event['record_date']
    target = ROOT/spec['output']
    target.parent.mkdir(parents=True,exist_ok=True)
    result = dict(status='PASS_V148_CLOSED_SHARE_MOVEMENT_AND_CASH_TERMS',verified_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(protocol),accepted_events=[event],reviewed_pages=spec['reviewed_pages'],
        source_evidence_is_broker_receipt=False,historical_signal_pit_certified=False,qualified_win_rate=None)
    with target.open('x') as stream:
        json.dump(result,stream,ensure_ascii=False,indent=2,allow_nan=False)
        stream.write('\n')
    print(result['status'], event['cash_per_share'],event['announced_net_cash_per_share'],event['pay_date'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('protocol')
    run(parser.parse_args().protocol)
