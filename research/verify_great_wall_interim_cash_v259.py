"""Bind the implemented A-share cash dividend to the issued-share reconciliation."""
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

    quote('identity', 'implementation', 1, r'证券代码：601633\s+证券简称：长城汽车')
    quote('record_ex_payment', 'implementation', 1, r'Ａ股\s+2021/3/8\s+－\s+2021/3/9\s+2021/3/9')
    quote('approval_date', 'implementation', 1,
          r'2021\s*年\s*2\s*月\s*24\s*日的\s*2021\s*年\s*第二次临时股东大会审议通过')
    total, cash, distribution = quote('implemented_terms', 'implementation', 1,
          r'总股本\s*([\d,]+)\s*股为基数，每\s*股派发现金红利\s*([\d.]+)\s*元（含税）\s*，共计派发现金红利\s*([\d,.]+)\s*元')
    quote('initial_personal_tax', 'implementation', 2,
          r'本公司暂不扣缴个人所得税，现金红利按照每股\s*0\.28\s*元派发')
    quote('short_and_medium_tier', 'implementation', 2,
          r'实际税负为\s*20%；持股期限在\s*1\s*个月以上至\s*1\s*年（含\s*1\s*年）的，实际税')
    quote('medium_and_long_tier', 'implementation', 3,
          r'负为\s*10%；持股期限超过\s*1\s*年的，股息红利所得暂免征收个人所得税')
    quote('approved_proposal', 'vote', 2,
          r'关于\s*2020\s*年前三季度利润分配方案的议案\s+审议结果：通过')
    quote('adopted_cash_per_share', 'proposal', 1, r'每股派发现金红利人民币\s*0\.28\s*元（含税）')
    quote('issued_share_report_clock', 'capital', 1,
          r'截至月份（日／月／年）：\s*31/03/2021[\s\S]*?公司名稱\s*長城汽車股份有限公司')
    h_before, a_before, h_after, a_after = quote('issued_a_h_reconciliation', 'capital', 2,
          r'上月底結存\s*H\s*股\s*([\d,]+)\s*A\s*股\s*([\d,]+)\s*不適用\s*不適用\s*'
          r'本月增加／（減少）\s*(?:不適用\s*){4}本月底結存\s*([\d,]+)\s+([\d,]+)')
    quote('bonus_category', 'capital', 10, r'4\.\s*紅股發行[\s\S]*?不適用')
    quote('scrip_category', 'capital', 10, r'5\.\s*以股代息[\s\S]*?不適用')
    quote('issued_share_total_all_categories', 'capital', 12,
          r'本月普通股增加／（減少）總額（即\s*A\s*至\s*E\s*項的總和）：\s*\(1\)\s*不適用\s*\(2\)\s*不適用')
    assert (h_before, a_before) == (h_after, a_after)
    assert int(h_before.replace(',', '')) + int(a_before.replace(',', '')) == int(total.replace(',', ''))
    assert Decimal(cash) == Decimal('.28') and Decimal(cash) * int(total.replace(',', '')) == Decimal(distribution.replace(',', ''))
    implementation = documents['implementation']
    event = dict(event_id='v259_sh601633_2021-03-09', symbol='sh601633', announcement_date='2021-03-03',
                 record_date='2021-03-08', ex_date='2021-03-09', pay_date='2021-03-09',
                 cash_per_share=cash, bonus_per_share='0', transfer_per_share='0', tax_regime='modern',
                 tax_conflict=False, primary_verified=True, primary_sha256=sha(implementation),
                 source_file=implementation, field_evidence=evidence)
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True)
    write(output, dict(status='PASS_GREAT_WALL_INTERIM_CASH_AND_ISSUED_SHARE_RECONCILIATION', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), accepted_events=[event], qualified_win_rate=None))
    print(output)


if __name__ == '__main__':
    verify(sys.argv[1])
