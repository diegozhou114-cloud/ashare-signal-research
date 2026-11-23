"""Review the implemented cash event against the adopted explicit zero-share proposal."""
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
    sources = {}
    for collection in spec['collections']:
        for receipt in read(collection)['results']:
            if receipt['ok']:
                response = receipt['response']
                assert response['http_status'] == 200 and sha(response['file']) == response['sha256']
                sources[receipt['announcement_id']] = response['file']
    original = spec['implementation']
    sources['1205840404'] = original
    evidence = {}

    def clause(key, document, page, pattern):
        source = sources[document]
        text = PdfReader(ROOT / source).pages[page - 1].extract_text()
        match = re.search(pattern, text)
        assert match is not None, key
        evidence[key] = dict(source_file=source, source_sha256=sha(source), page=page, start=match.start(),
                             end=match.end(), quote=match[0])
        return match.groups()

    clause('proposal_zero_shares', '1205362954', 1,
           r'6,015,730,878\s*股为基数，向全体股东每\s*10\s*股派\s*发现金红利\s*6\s*元（含税）\s*，送红股\s*0\s*股（含税）\s*，不以公积金转增股本')
    clause('approved_item', '1205776849', 4, r'会议表决通过《关于公司\s*2018\s*年半年度利润分配的预案》')
    shares, per_ten, paid_total = clause('approved_total', '1205776849', 4,
        r'按公司总股本\s*([\d,]+)\s*股计，\s*向全体股东每\s*10\s*股派发现金\s*([\d.]+)\s*元\s*（含税）\s*，\s*共计派发现金\s*([\d,.]+)\s*元')
    clause('identity', '1205840404', 1, r'证券代码：000651\s+证券简称：\s*格力电器')
    clause('implementation_matches', '1205840404', 1, r'本次实施的权益分派方案与股东大会审议通过的权益分派方案一致')
    implemented, = clause('actual_cash', '1205840404', 1, r'向全体股东每\s*10\s*股派\s*([\d.]+)\s*元人民币现金')
    clause('ex_and_record', '1205840404', 2, r'股权登记日为：\s*2019\s*年\s*2\s*月\s*22\s*日，\s*除权除息日为：\s*2019\s*年\s*2\s*月\s*25\s*日')
    clause('payment', '1205840404', 2, r'现金红利将于\s*2019\s*年\s*2\s*月\s*25\s*日')
    clause('no_withholding', '1205840404', 1, r'本公司暂不扣缴个人所得税，\s*待个人转让股票时')
    short, medium = clause('holding_tiers', '1205840404', 2,
        r'每\s*10\s*股补缴税款\s*([\d.]+)\s*元；[\s\S]*?每\s*10\s*股补缴税款\s*([\d.]+)\s*元；\s*持股超过\s*1\s*年的，不需补缴税款')
    gross = Decimal(implemented) / 10
    assert Decimal(implemented) == Decimal(per_ten) == 6
    assert gross * Decimal(shares.replace(',', '')) == Decimal(paid_total.replace(',', ''))
    assert Decimal(short) == gross * 2 and Decimal(medium) == gross
    event = dict(event_id='v249_sz000651_2019-02-25', symbol='sz000651', announcement_date='2019-02-19',
                 record_date='2019-02-22', ex_date='2019-02-25', pay_date='2019-02-25',
                 cash_per_share=str(gross), bonus_per_share='0', transfer_per_share='0', tax_regime='modern',
                 tax_conflict=False, primary_verified=True, primary_sha256=sha(original), source_file=original,
                 field_evidence=evidence)
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True)
    write(output, dict(status='PASS_GREE_ADOPTED_PURE_CASH', checked_at=utcnow(), protocol_sha256=sha(protocol),
                       accepted_events=[event], actual_broker_reconciled=False, qualified_win_rate=None))
    print(output)


if __name__ == '__main__':
    verify(sys.argv[1])
