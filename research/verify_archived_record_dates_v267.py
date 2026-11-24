"""Bind exact A-share record and ex-dates to issuer implementation originals."""
from datetime import date
import re
import sys
import unicodedata

from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


def normalized(page):
    return ''.join(unicodedata.normalize('NFKC', page.extract_text()).split())


def date_patterns(day):
    day = date.fromisoformat(day)
    return (rf'{day.year}年0?{day.month}月0?{day.day}日',
            rf'{day.year}/0?{day.month}/0?{day.day}')


def verify(protocol):
    committed(protocol)
    spec = read(protocol)
    for filename, digest in spec['frozen_sha256'].items():
        assert sha(filename) == digest, filename
    facts = []
    for item in spec['targets']:
        symbol, record, ex = (item[k] for k in ('symbol', 'record_date', 'ex_date'))
        original = item['primary']
        pages = PdfReader(ROOT / original).pages
        assert symbol[2:] in normalized(pages[0])[:220], original
        rec_cn, rec_table = date_patterns(record)
        ex_cn, ex_table = date_patterns(ex)
        # Match either adjacent dated clauses or the A-share row under the
        # exchange's labelled record-date and ex-date table columns.
        prose = rf'股权登记日(?:为|是)?[:：]?{rec_cn}.{{0,36}}?除(?:权(?:除息|\(息\))?|息)日(?:为|是)?[:：]?{ex_cn}'
        table = rf'股权登记日最后交易日除权\(息\)日.{{0,40}}?A股{rec_table}[-−—]{ex_table}(?=20\d\d/|\D|$)'
        for index, page in enumerate(pages[:4], 1):
            text = normalized(page)
            match = re.search(prose, text) or re.search(table, text)
            if match:
                break
        else:
            raise ValueError('Exact A-share date pair not found in ' + original)
        for corrected in item['corrections']:
            text = ''.join(normalized(page) for page in PdfReader(ROOT / corrected).pages)
            assert symbol == 'sh603019' and 'QFII' in text and '代扣税款内容出现了计算错误' in text
            assert '上述更正内容不会对本次现金红利派发造成影响' in text
            assert not any(label in text for label in ('股权登记日', '除权(息)日', '除权除息日'))
        item = dict(item, event_key=f'{symbol}:{ex}', event_id=f'v267_{symbol}_{ex}',
                    page=index, normalized_span=[match.start(), match.end()], quote=match[0])
        facts.append(item)
    assert len(facts) == 18 and len({item['event_key'] for item in facts}) == 18
    report = ROOT / spec['report']
    report.parent.mkdir(parents=True, exist_ok=True)
    write(report, dict(status='PASS_A_SHARE_PRIMARY_RECORD_DATES', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), accepted_events=facts, share_terms_verified=False))
    print(report)


if __name__ == '__main__':
    verify(sys.argv[1])
