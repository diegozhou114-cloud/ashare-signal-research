"""Bind the A-share implementation to Xinhua's audited August share return."""
from decimal import Decimal
import re
import sys

from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def verify(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    documents = spec['documents']
    evidence = {}

    def quote(key, name, page, pattern):
        file = documents[name]
        body = PdfReader(ROOT / file).pages[page - 1].extract_text()
        match = re.search(pattern, body)
        assert match is not None, key
        evidence[key] = dict(source_file=file, source_sha256=sha(file), page=page, start=match.start(),
                             end=match.end(), quote=match[0])
        return match.groups()

    quote('identity', 'implementation', 1, r'证券代码：000756\s+证券简称：\s*新华制药')
    quote('adopted_matches_implementation', 'implementation', 1,
          r'本次实施的派息方案与\s*2021\s*年度周年股东大会审议通过的分配方案一致')
    outstanding, a_shares, h_shares, per_ten = quote('only_cash_terms', 'implementation', 1,
          r'现有总股本\s*([\d,]+)\s*股为基数（其中\s*A\s*股\s*([\d,]+)\s*股，H\s*股\s*([\d,]+)\s*股）\s*，向全体股东每\s*10\s*股派人民币\s*([\d.]+)\s*元现金')
    quote('record_ex_date', 'implementation', 2,
          r'A\s*股股权登记日为：2022\s*年\s*8\s*月\s*4\s*日，A\s*股除权除息日为：2022\s*年\s*8\s*月\s*5\s*日')
    quote('payment', 'implementation', 2, r'代派的\s*A\s*股现金红利将于\s*2022\s*年\s*8\s*月\s*5\s*日')
    quote('no_upfront_tax', 'implementation', 1, r'本公司暂不扣缴个人所得税，待个人转让股票时')
    short, medium = quote('supplement', 'implementation', 1,
          r'每\s*10\s*股补缴税款\s*([\d.]+)\s*元；[^；]+每\s*10\s*股补缴税款\s*([\d.]+)\s*元；持股超过\s*1\s*年的，不需补缴税款')
    quote('approved_decision', 'vote', 3, r'审议通过了普通决议案《关于二零二一年度利润分配方案的议案》')
    approved, = quote('approved_total', 'vote', 3,
          r'按(?:照)?公司最新股本总额\s*669,627,235\s*股为基数，向全体股东派发二零二一年末期股息每股人民币\s*([\d.]+)\s*元')
    quote('hkex_month_and_identity', 'capital', 1,
          r'For the month ended: 31 August 2022[^\n]*\s+To[^\n]*\s+Name of Issuer: Shandong Xinhua Pharmaceutical Company Limited')
    for label, code, shares in [('a_shares', '000756', a_shares), ('h_shares', '00719', h_shares)]:
        quote(label, 'capital', 2, rf'Stock code {code} Description [AH] Shares\s+Balance at close of preceding month '
              + re.escape(shares) + r'\s+Increase / decrease \(-\)\s+Balance at close of the month ' + re.escape(shares))
    quote('no_option_issuance', 'capital', 3, r'Total funds raised during the month from exercise of options: RMB 0')
    quote('no_other_share_movements', 'capital', 4, r'\(E\)\. Other Movements in Issued Share Not applicable')
    assert sum(int(x.replace(',', '')) for x in (a_shares, h_shares)) == int(outstanding.replace(',', '')) == 669627235
    cash = Decimal(per_ten) / 10
    assert cash == Decimal(approved) == Decimal('.15') and Decimal(short) == cash * 2 and Decimal(medium) == cash
    original = documents['implementation']
    event = dict(event_id='v262_sz000756_2022-08-05', symbol='sz000756', announcement_date='2022-07-29',
                 record_date='2022-08-04', ex_date='2022-08-05', pay_date='2022-08-05',
                 cash_per_share=str(cash), bonus_per_share='0', transfer_per_share='0', tax_regime='modern',
                 tax_conflict=False, primary_verified=True, primary_sha256=sha(original),
                 source_file=original, field_evidence=evidence)
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True)
    write(output, dict(status='PASS_XINHUA_A_SHARE_CASH_AND_AUGUST_CAPITAL_RECONCILIATION', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), accepted_events=[event], qualified_win_rate=None))
    print(output)


if __name__ == '__main__':
    verify(sys.argv[1])
