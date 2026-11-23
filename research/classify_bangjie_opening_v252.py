"""Verify the adjacent Bangjie pause for the archived sell scenarios."""
import re
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from asr_net_cohorts_v94 import BoundedFrames
import classify_zunyou_opening_v251 as previous
from run_cash_conservation_v139 import ROOT, read, sha


def source(spec):
    packet = read(spec['issuer_receipt'])
    receipt, = packet['results']
    assert receipt['announcement_id'] == '1225195300' and receipt['ok']
    reply = receipt['response']
    file = reply['file']
    assert reply['http_status'] == 200 and sha(file) == reply['sha256']
    page = PdfReader(ROOT / file).pages[0].extract_text()
    assert re.search(r'证券代码：\s*002634\s*证券简称：棒杰股份', page)
    excerpt = re.search(r'股票于\s*2026\s*年\s*4\s*月\s*27\s*日（星期一）停牌一天，并于\s*2026\s*年\s*4\s*月\s*28\s*日（星期二）开市起复牌', page)
    assert excerpt and '被实施退市风险警示和其他风险警' in page
    stock, halt, resume = 'sz002634', '2026-04-27', '2026-04-28'
    dates = pd.DatetimeIndex(pd.read_csv(ROOT / spec['calendar'], usecols=['date'], parse_dates=['date']).date)
    assert dates.get_loc(resume) == dates.get_loc(halt) + 1
    bars = BoundedFrames()[stock]
    assert pd.Timestamp(halt) not in bars.index and bars.loc[resume, 'raw_open'] > 0 and bool(bars.loc[resume, 'is_st'])
    fact = dict(fact_id='CNINFO-1225195300-SZ002634-FULL-DAY', symbol=stock, start_date=halt,
                start_precision='OPEN', end_date=resume, end_kind='RESUMPTION_EXCLUSIVE')
    citation = dict(source_file=file, source_sha256=sha(file), page=1, start=excerpt.start(),
                    end=excerpt.end(), quote=excerpt[0])
    return fact, dates, citation


if __name__ == '__main__':
    with patch.object(previous, 'source', source):
        previous.run(sys.argv[1])
