"""Reconcile Yonyou's adopted cash distribution, share credit, and premium."""
from decimal import Decimal
import re
import sys

from bs4 import BeautifulSoup
from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def verify(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    evidence = {}

    def clause(key, document, page, pattern):
        file = spec['documents'][document]
        if page is None:
            html = (ROOT / file).read_bytes()
            body = ''.join(BeautifulSoup(html, 'html.parser').get_text(' ', strip=True).split())
        else:
            body = PdfReader(ROOT / file).pages[page - 1].extract_text()
        match = re.search(pattern, body)
        assert match is not None, key
        evidence[key] = dict(source_file=file, source_sha256=sha(file), page=page,
                             start=match.start(), end=match.end(), quote=match[0])
        return match.groups()

    clause('identity', 'implementation', 1, r'股票简称：用友软件\s+股票代码：600588')
    cash, shares = clause('distribution', 'implementation', 1,
                          r'每股派发现金红利\s*([\d.]+)\s*元（含税）并转增\s*([\d.]+)\s*股')
    clause('clocks', 'implementation', 1,
           r'股权登记日：2014\s*年\s*4\s*月\s*22\s*日\s*\s*除权除息日：2014\s*年\s*4\s*月\s*23\s*日\s*\s*新增股份可上市流通日：2014\s*年\s*4\s*月\s*24\s*日\s*\s*现金红利发放日：2014\s*年\s*4\s*月\s*29\s*日')
    clause('registered_credit', 'implementation', 3,
           r'公司所分派股份\s*于\s*2014\s*年\s*4\s*月\s*22\s*日上海证券交易所收市后直接计入公司股东账户')
    initial, net = clause('announced_initial_cash_tax', 'implementation', 2,
                          r'暂按\s*([\d.]+)%的税率统一代扣代缴个人所得税，实际派发现金红利为每股人民\s*币\s*([\d.]+)\s*元')
    cash_ten, = clause('adopted_cash', 'vote', 2,
                       r'审议通过了《公司2013年度利润分配方案》[\s\S]+?每\s*10\s*股派发现金股利\s*([\d.]+)\s*元')
    base, transfer_ten, added, total = clause('adopted_transfer', 'vote', 2,
        r'审议通过了《公司2013年度资本公积金转增股本方案》\s*公司以\s*2013\s*年末总股本\s*([\d,]+)\s*股为基数，\s*拟向全体股东每\s*10\s*股转增\s*([\d.]+)\s*股，共计转增\s*([\d,]+)\s*股，转增股本后，公司总股本\s*([\d,]+)\s*股')
    prior, decrease, remaining = clause('premium_transfer_table', 'half_year', 127,
                                        r'股本溢价\(注1\)\s+([\d,]+)\s+-\s+([\d,]+)\s+([\d,]+)')
    clause('premium_source_note', 'half_year', 127, r'股本溢价的减少是由于本年度进行资本公积转增股本所致')
    clause('premium_tax_rule', 'premium_tax', None,
           '股份制企业股票溢价发行收入所形成的资本公积金。将此转增股本由个人取得的数额，不作为应税所得征收个人所得税')
    clause('short_and_medium_tax_rule', 'legacy_tax', None,
           '持股期限在1个月以内（含1个月）的，其股息红利所得全额计入应纳税所得额；持股期限在1个月以上至1年（含1年）的，暂减按50%计入应纳税所得额；持股期限超过1年的，暂减按25%计入应纳税所得额。上述所得统一适用20%的税率')
    base, added, total, prior, decrease, remaining = (
        int(value.replace(',', '')) for value in (base, added, total, prior, decrease, remaining))
    assert base + added == total and prior - decrease == remaining and decrease == added
    assert Decimal(cash_ten) / 10 == Decimal(cash) and Decimal(transfer_ten) / 10 == Decimal(shares)
    upfront = Decimal(initial) / 100
    assert Decimal(net) == Decimal(cash) * (1 - upfront)
    source = spec['documents']['implementation']
    event = dict(event_id='v264_sh600588_2014-04-23', symbol='sh600588', announcement_date='2014-04-17',
                 record_date='2014-04-22', ex_date='2014-04-23', pay_date='2014-04-29',
                 announced_credit_after_close='2014-04-22', credit_date='2014-04-23',
                 issuer_listing_date='2014-04-24', first_trading_date='2014-04-24',
                 cash_per_share=cash, bonus_per_share='0', transfer_per_share=shares,
                 announced_net_cash_per_share=net,
                 announced_short_supplement_per_old_share=str(Decimal(cash) * (Decimal('.20') - upfront)),
                 announced_medium_supplement_per_old_share=str(Decimal(cash) * (Decimal('.10') - upfront)),
                 supplement_derivation='PRETAX_CASH_TIMES_STATUTORY_TAX_NET_OF_ISSUER_WITHHOLDING',
                 tax_regime='legacy', primary_verified=True, tax_conflict=False, literal_mixed_coefficients=True,
                 source_file=source, primary_sha256=sha(source), field_evidence=evidence,
                 actual_share_credit_time=None)
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True)
    write(output, dict(status='PASS_YONYOU_CASH_AND_STOCK_PREMIUM_TRANSFER', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), accepted_events=[event]))
    print(output)


if __name__ == '__main__':
    verify(sys.argv[1])
