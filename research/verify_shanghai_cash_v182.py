"""Verify two Shanghai cash distributions against adopted proposals."""

from datetime import datetime, timezone
from decimal import Decimal as D, ROUND_HALF_UP
import json
import subprocess
import sys

from pypdf import PdfReader

from verify_great_wall_cash_v148 import ROOT, match, read, sha

CASES = {
    'sh600598': {
        'plan': '1216260965', 'vote': '1216490949', 'vote_page': 3,
        'approval': r'5、议案名称：关于2022年度利润分配预案的议案审议结果：通过',
        'terms': r'每10股派发现金股利([0-9.]+)元（含税），不送红股，不实施资本公积金转增股本',
        'divisor': 10, 'meeting': r'2023年4月20日的2022年年度股东大会审议通过',
        'initial': r'公司暂不扣缴个人所得税，每股派发现金红利([0-9.]+)元',
    },
    'sh603883': {
        'plan': '1221050636', 'vote': '1221233643', 'vote_page': 2,
        'approval': r'1、议案名称：《关于公司2024年半年度利润分配预案的议案》审议结果：通过',
        'terms': r'每股派发现金红利([0-9.]+)元（含税），不进行资本公积转增股本，不送红股',
        'divisor': 1, 'meeting': r'2024年9月18日的2024年第二次临时股东大会审议通过',
        'initial': r'在公司派发现金红利时暂不扣缴所得税，实际派发现金红利为每股([0-9.]+)元',
    },
}


def run(protocol):
    spec = read(protocol)
    if (ROOT / protocol).read_bytes() != subprocess.check_output(
        ['git', 'show', 'HEAD:' + protocol], cwd=ROOT
    ):
        raise ValueError('Unregistered cash verification')
    for path, expected in spec['frozen_sha256'].items():
        if sha(path) != expected:
            raise ValueError('Changed original: ' + path)
    dates = read(spec['date_source'])
    assert dates['status'] == 'PASS_V179_SPATIAL_A_SHARE_TABLE_AND_ORIGINAL_RECEIPT_REVIEW'
    receipt = read(spec['collection'])
    assert receipt['protocol_sha256'] == sha(spec['collection_protocol'])
    declared = {row['announcement_id']: row for row in read(spec['collection_protocol'])['documents']}
    downloaded = {row['announcement_id']: row for row in receipt['results']}
    events = []
    for entry in dates['verified_date_events']:
        symbol = entry['symbol']
        if symbol not in CASES:
            continue
        case = CASES[symbol]
        original = entry['primary_source_file']
        assert sha(original) == entry['primary_source_sha256']
        sources = {'implementation': original}
        for role in ('plan', 'vote'):
            ident = case[role]
            row = downloaded[ident]
            assert row['ok'] and row['url'] == declared[ident]['url']
            assert declared[ident]['symbol'] == symbol
            sources[role] = row['response']['file']
            assert sha(sources[role]) == row['response']['sha256']
        documents = {role: PdfReader(ROOT / path) for role, path in sources.items()}
        refs = {}

        def bind(name, role, page, pattern):
            span, found = match(documents[role].pages[page - 1].extract_text() or '', pattern)
            refs[name] = dict(source_file=sources[role], page=page, **span)
            return found

        for role in sources:
            bind(role + '_identity', role, 1, r'证券代码[:：]' + symbol[2:])
        gross, = bind('approved_zero_share_components', 'plan', 1, case['terms']).groups()
        bind('vote_passed', 'vote', case['vote_page'], case['approval'])
        bind('implemented_after_approval', 'implementation', 1, case['meeting'])
        shares, actual, total = bind(
            'implemented_terms', 'implementation', 1,
            r'本次利润分配以方案实施前的公司总股本([0-9,]+)股为基数，'
            r'每股派发现金红利([0-9.]+)元（含税），共计派发现金红利([0-9,.]+)元',
        ).groups()
        net, = bind('ordinary_initial_cash', 'implementation', 2, case['initial']).groups()
        bind('individual_tax_scope', 'implementation', 2,
             r'对于(?:持有本公司无限售条件流通股的)?个人股东及证券投资基金')
        if symbol == 'sh600598':
            bind('short_and_medium_tax_tiers', 'implementation', 2,
                 r'持股期限在1个月以内（含1个月）的，其股息红利所得全额计入应纳税所得额；'
                 r'持股期限在1个月以上至1年（含1年）的，暂减按50%计入应纳税所得额；'
                 r'上述所得统一适用20%的税率计征个人所得税')
        else:
            bind('short_and_medium_tax_tiers', 'implementation', 2,
                 r'持股期限在1个月以内（含1个月）的，其股息红利所得全额计入应纳税所得额，'
                 r'实际税负为20%；持股期限在1个月以上至1年\(含1年\)的，暂减按50%计$')
            bind('medium_tax_continued', 'implementation', 3,
                 r'^入应纳税所得额，实际税负为10%')
        bind('ordinary_payment', 'implementation', 2,
             r'无限售条件流通股的红利委托中国结算上海分公司通过其资金清算系统')
        shares = int(shares.replace(',', ''))
        gross = D(gross) / case['divisor']
        assert gross == D(actual) == D(net) > 0
        assert (shares * gross).quantize(D('.01'), rounding=ROUND_HALF_UP) == D(total.replace(',', ''))
        pay_dates = {row['cash_payment_date'] for row in entry['verified_a_share_rows']}
        assert pay_dates == {entry['ex_date']}
        events.append(dict(
            event_id='v182_' + symbol + '_' + entry['ex_date'], symbol=symbol,
            announcement_id=entry['primary_announcement_id'],
            announcement_date=entry['primary_announcement_date'], record_date=entry['record_date'],
            ex_date=entry['ex_date'], pay_date=entry['ex_date'], cash_per_share=str(gross),
            announced_net_cash_per_share=str(gross),
            announced_short_supplement_per_old_share=str(gross * D('.20')),
            announced_medium_supplement_per_old_share=str(gross * D('.10')),
            bonus_per_share='0', transfer_per_share='0', tax_regime='modern', market_scope='A_SHARE',
            investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL', primary_verified=True,
            tax_conflict=False, source_file=original, primary_sha256=sha(original),
            approved_basis_shares=shares, literal_zero_components=True, field_evidence=refs,
            actual_cash_credit_verified=False, actual_tax_debit_verified=False,
            full_PIT_certified=False, original_signal_pit_available=False,
            retrospective_settlement_only=True,
        ))
    assert {event['symbol'] for event in events} == set(CASES)
    path = ROOT / spec['output']
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        json.dump(dict(
            status='PASS_V182_TWO_SHANGHAI_ADOPTED_CASH_EVENTS',
            verified_at=datetime.now(timezone.utc).isoformat(),
            protocol_sha256=sha(protocol), accepted_events=events,
            source_terms_still_unknown=['sh603012'], qualified_win_rate=None,
        ), stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print([(e['symbol'],e['cash_per_share'],e['pay_date']) for e in events])


if __name__ == '__main__':
    run(sys.argv[1])
