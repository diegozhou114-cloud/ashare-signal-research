"""Bind China Meheco's implemented cash and stock dividend to original evidence."""
import re
import sys
from decimal import Decimal, ROUND_HALF_UP

from pypdf import PdfReader

from bonus_tax_v27 import dividend_components
from run_cash_conservation_v139 import ROOT, read, sha, write
from asr_signal_audit_v87 import committed
from asr_eastmoney_pairs_v78 import utcnow


def verify(protocol):
    committed(protocol)
    spec = read(protocol)
    for source, digest in spec['frozen_sha256'].items():
        if sha(source) != digest:
            raise ValueError('Changed evidence: ' + source)
    packet = read(spec['collection'])
    for retrieval in packet['results']:
        source = retrieval['response']
        assert retrieval['ok'] and source['http_status'] == 200 and sha(source['file']) == source['sha256']
    implementation, = [r for r in read(spec['implementation_catalog'])
                       if r['announcement_id'] == '1213741008' and r['symbol'] == 'sh600056']
    assert implementation['download_ok'] and sha(implementation['file']) == implementation['sha256']
    files = {r['announcement_id']: r['response']['file'] for r in packet['results']}
    files[implementation['announcement_id']] = implementation['file']
    readers = {identity: PdfReader(ROOT / source) for identity, source in files.items()}
    evidence = {}

    def check(key, identity, page, pattern):
        source = files[identity]
        text = readers[identity].pages[page - 1].extract_text()
        match = re.search(pattern, text)
        if match is None:
            raise ValueError('Missing issuer clause: ' + key)
        evidence[key] = dict(source_file=source, source_sha256=sha(source), page=page,
                             start=match.start(), end=match.end(), quote=match[0])
        return match.groups()

    check('security', '1213741008', 1, r'证券代码：600056\s+证券简称：中国医药')
    cash, bonus = check('cash_and_stock_dividend', '1213741008', 1,
                        r'A\s*股每股现金红利\s*([\d.]+)\s*元（含税）\s*每股派送红股\s*([\d.]+)\s*股')
    record, ex, listing, pay = check('register_ex_listing_and_cash', '1213741008', 2,
        r'Ａ股\s+2022/6/(\d+)\s+－\s+2022/6/(\d+)\s+2022/6/(\d+)\s+2022/6/(\d+)')
    assert (record, ex, listing, pay) == ('23', '24', '27', '24')
    paid, = check('domestic_unrestricted_cash_net', '1213741008', 2,
        r'股息红利时暂不扣缴个人所得税，实际每股派发现金红利\s*([\d.]+)\s*元')
    assert paid == cash
    check('short_rate', '1213741008', 2, r'实际税负为\s*20%')
    check('medium_and_long_rate', '1213741008', 3,
          r'实际税负为\s*10%；持股期限超过\s*1\s*年的，暂免征收个人所得税')
    check('approved_zero_transfer', '1213268000', 1, r'公司\s*2021\s*年度不实施公积金转增股本')
    check('adoption', '1213437102', 3, r'6、议案名称：公司\s*2021\s*年度利润分配方案\s*审议结果：通过')
    before, issued, after = check('implemented_share_count', '1213741008', 3,
                                 r'三、股份总数\s+([\d,]+)\s+([\d,]+)\s+([\d,]+)')
    check('completion', '1214427598', 36, r'2022\s*年\s*6\s*月\s*24\s*日，\s*根据股东大\s*会决议，\s*公司完成权益分派的实施工作')
    shares_before, shares_after, capital_before, capital_after = check('registered_capital', '1214427598', 159,
        r'公司总股本由\s*([\d,]+)\s*股增至\s*([\d,]+)\s*股，注册资本由\s*([\d,]+)\s*元增至\s*([\d,]+)\s*元')
    assert (before, after) == (shares_before, shares_after)
    convert = lambda value: Decimal(value.replace(',', ''))
    assert convert(after) - convert(before) == convert(issued)
    assert (convert(before) * Decimal(bonus)).quantize(Decimal(1), ROUND_HALF_UP) == convert(issued)
    face = (convert(capital_after) - convert(capital_before)) / convert(issued)
    assert all(q == c for q, c in [(shares_before, capital_before), (shares_after, capital_after)]) and face == 1

    rule = read(spec['tax_review'])['rules']['bonus_face_income']
    assert sha(rule['evidence']['source_file']) == rule['evidence']['source_sha256']
    assert '应以派发红股的股票票面金额为收入额' in rule['evidence']['quote']
    tax = dividend_components(cash=cash, bonus=bonus, nominal_cny=face, transfer='0',
                              transfer_tax='OTHER_OR_UNKNOWN', record_date='2022-06-' + record)
    event = dict(event_id='v246_sh600056_2022-06-24', symbol='sh600056', announcement_id='1213741008',
                 announcement_date=implementation['published_date'], record_date='2022-06-' + record,
                 ex_date='2022-06-' + ex, pay_date='2022-06-' + pay, credit_date='2022-06-' + ex,
                 issuer_listing_date='2022-06-' + listing, first_trading_date='2022-06-28',
                 share_recognition='SIMULATED_ENTITLEMENT_FOR_VALUATION_FROM_EX_DATE_ONLY',
                 actual_share_credit_time=None, cash_per_share=cash, bonus_per_share=bonus, transfer_per_share='0',
                 announced_net_cash_per_share=paid, stock_dividend_face_cny=str(face),
                 original_share_taxable_income=tax['full_income_cny_per_old_share'],
                 announced_short_supplement_per_old_share=tax['by_holding_tier']['SHORT']['full_final_tax_cny_per_old_share'],
                 announced_medium_supplement_per_old_share=tax['by_holding_tier']['MEDIUM']['full_final_tax_cny_per_old_share'],
                 tax_regime='modern', tax_conflict=False, primary_verified=True, literal_mixed_coefficients=True,
                 market_scope='A_SHARE', investor_scope='ORDINARY_UNRESTRICTED_INDIVIDUAL',
                 source_file=implementation['file'], primary_sha256=implementation['sha256'], field_evidence=evidence)
    result = dict(status='PASS_CHINA_MEHECO_IMPLEMENTED_STOCK_DIVIDEND_AND_TAX_BASIS', checked_at=utcnow(),
                  protocol_sha256=sha(protocol), accepted_events=[event], nominal_value_basis='REGISTERED_CAPITAL_CHANGE_PER_ISSUED_SHARE',
                  face_value_rule=rule, qualifying_broker_statement=False, qualified_win_rate=None)
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True, exist_ok=True)
    write(output, result)
    print(output)


if __name__ == '__main__':
    verify(sys.argv[1])
