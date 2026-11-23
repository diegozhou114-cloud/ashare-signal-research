"""Check the zero-trade session between the documented reopening dates."""
from decimal import Decimal
import re
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from asr_batch_market_data import normalize
from asr_net_cohorts_v94 import BoundedFrames
import classify_archived_halts as engine
from run_cash_conservation_v139 import ROOT, read, sha


def audit_sources(spec, calendar):
    symbol, before, day, after = 'sz002597', '2014-09-29', '2014-09-30', '2014-10-08'
    assert calendar[calendar.get_loc(before):calendar.get_loc(after) + 1].strftime('%Y-%m-%d').tolist() == [before, day, after]
    raw = read(spec['baostock_receipt'])
    assert raw['symbol'] == symbol and raw['error_code'] == '0' and raw['adjustflag'] == '3'
    records = [dict(zip(raw['fields'], r, strict=True)) for r in raw['rows']]
    record, = [r for r in records if r['date'] == day and r['code'] == 'sz.002597']
    assert record['tradestatus'] == '0' and Decimal(record['volume']) == Decimal(record['amount']) == 0
    trading = read(spec['tickflow_response'])['data']
    assert set(trading) == {'002597.SZ'}
    bars = normalize(trading['002597.SZ'], before, after)
    table = BoundedFrames()[symbol]
    assert bars.date.tolist() == [before, after] and pd.Timestamp(day) not in table.index
    assert bars.raw_open.tolist() == [table.at[pd.Timestamp(d), 'raw_open'] for d in (before, after)]
    issuer = {}
    for d, item in spec['issuer_reopenings'].items():
        file = item['file']
        text = re.sub(r'\s+', '', PdfReader(ROOT / file).pages[0].extract_text())
        assert '证券代码：002597' in text[:250]
        match = re.search(item['pattern'], text)
        assert match and '开市起复牌' in match[0]
        issuer[d] = dict(file=file, sha256=sha(file), page=1, compact_start=match.start(),
                         compact_end=match.end(), quote=match[0])
    fact = dict(fact_id='CNINFO-BAOSTOCK-TICKFLOW-SZ002597-2014-09-30', symbol=symbol,
                start_date=day, start_precision='OPEN', end_date=day, end_kind='CONFIRMED_THROUGH_INCLUSIVE')
    return [fact], {fact['fact_id']: dict(issuer=issuer, status_receipt=spec['baostock_receipt'],
        tickflow_response=spec['tickflow_response'], status=record['tradestatus'], volume=record['volume'],
        turnover=record['amount'])}


if __name__ == '__main__':
    with patch.object(engine, 'audit_sources', audit_sources):
        engine.run(sys.argv[1])
