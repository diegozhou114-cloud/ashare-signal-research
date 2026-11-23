"""Check alternate issuer wording and a two-page withholding paragraph."""
import re
import sys
from unittest.mock import patch

from pypdf import PdfReader

import review_common_cohort_cash_terms as base
from review_common_cohort_record_dates import page_text, evidence
from run_cash_conservation_v139 import ROOT

APPROVAL = re.compile(base.APPROVAL.pattern +
    r'|\d{4}年\d{1,2}月\d{1,2}日(?:召开的?|的)[^。;]{0,24}股东(?:大会|会),?审议(?:并)?通过')
ZERO = re.compile(base.ZERO.pattern +
    r'|不(?:派送|送)红股、(?:也)?不转增股本'
    r'|不进行公积金转增股本、不送红股')
SH_TAX = re.compile(r'(?:实际税负|红利所得税率)为20%;'
    r'持股期限在1个月以上至1年\(含(?:1年|一年)\)的,'
    r'[^。]{0,70}?(?:实际税负|红利所得税率)为10%')
HONGBIN_AUTHORITY = re.compile(r'2025年5月20日的2024年年度股东大会授权董事会制定并实施具体的中期分红方案。'
    r'2025年10月28日,公司召开第九届董事会第五次会议,审议通过')
WITHHOLDING_TAIL = re.compile(r'^扣?缴个人所得税,每股实际派发现金红利为[\d.]+元人民币')
WITHHOLDING_HEAD = re.compile(r'持股1年以内\(含1年\)的,公司暂不扣?$')
original = base.verify_event


def verify_event(item):
    initial = base.INITIAL
    approval = APPROVAL
    split = item['symbol']=='sh600062'
    if split:
        pdf=PdfReader(ROOT/item['source_file'])
        raw=pdf.pages[2].extract_text()
        normalized,offsets=page_text(raw)
        head=WITHHOLDING_HEAD.search(normalized)
        if head is None or not WITHHOLDING_TAIL.match(page_text(pdf.pages[3].extract_text())[0]):
            raise ValueError('WITHHOLDING_PARAGRAPH_INTERRUPTED')
        initial=WITHHOLDING_TAIL
    if item['event_key']=='sh600475:2025-11-21':
        approval=HONGBIN_AUTHORITY
    with patch.multiple(base,ZERO=ZERO,APPROVAL=approval,SH_TAX=SH_TAX,INITIAL=initial):
        event=original(item)
    if split:
        event['field_evidence']['withholding_previous_page']=dict(source_file=item['source_file'],
            source_sha256=item['source_sha256'],**evidence(raw,offsets,3,head))
    event['event_id']=event['event_id'].replace('v202_','v203_',1)
    return event


if __name__=='__main__':
    with patch.object(base,'verify_event',verify_event):
        base.run(sys.argv[1])
