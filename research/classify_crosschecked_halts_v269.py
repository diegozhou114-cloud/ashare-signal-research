"""Reconcile three newly exposed order gaps against issuer and BaoStock records."""
from decimal import Decimal
import re
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

import classify_archived_halts as archived
from asr_forward_baostock_v54 import FIELDS
from asr_net_cohorts_v94 import BoundedFrames
from run_cash_conservation_v139 import ROOT, read, sha


def audit_sources(spec, calendar):
    frames = BoundedFrames()
    facts, evidence = [], {}
    for item in spec['halt_intervals']:
        symbol, start, resume = (item[key] for key in ('symbol', 'start_date', 'end_date'))
        sources = {}
        for role in ('start', 'resume'):
            file, clause = item[role]
            page = ''.join(PdfReader(ROOT / file).pages[0].extract_text().split())
            assert re.search(r'(?:证券|股票)代码[：:]' + symbol[2:], page[:400])
            match = re.search(clause, page)
            assert match
            sources[role] = dict(file=file, page=1, sha256=sha(file), quote=match[0])

        file = item['baostock']
        snapshot = read(file)
        assert snapshot['symbol'] == symbol and snapshot['adjustflag'] == '3' and snapshot['error_code'] == '0'
        assert (snapshot['query_start'], snapshot['query_end']) == (start, resume)
        assert snapshot['fields'] == FIELDS.split(',')
        expected = calendar[(calendar >= start) & (calendar <= resume)]
        assert expected[0] == pd.Timestamp(start) and expected[-1] == pd.Timestamp(resume)
        rows = [dict(zip(snapshot['fields'], row, strict=True)) for row in snapshot['rows']]
        assert [row['date'] for row in rows] == expected.strftime('%Y-%m-%d').tolist()
        assert all(row['code'] == symbol[:2] + '.' + symbol[2:] for row in rows)
        assert all(row['tradestatus'] == '0' and Decimal(row['volume']) == Decimal(row['amount']) == 0
                   for row in rows[:-1])
        frame = frames[symbol]
        assert frame.reindex(expected[:-1]).raw_open.isna().all()
        thaw = rows[-1]
        assert thaw['tradestatus'] == '1' and Decimal(thaw['volume']) > 0
        for price in ('open', 'high', 'low', 'close'):
            assert abs(float(thaw[price]) - frame.at[expected[-1], 'raw_' + price]) <= .011
        fact_id = f'CNINFO-BAOSTOCK-{symbol}-{start}'
        facts.append(dict(fact_id=fact_id, symbol=symbol, start_date=start, start_precision='OPEN',
                          end_date=resume, end_kind='RESUMPTION_EXCLUSIVE'))
        evidence[fact_id] = dict(issuer=sources, baostock=file, baostock_sha256=sha(file),
                                checked_no_trade_sessions=len(rows) - 1, resume_ohlc_checked=True)
    return facts, evidence


if __name__ == '__main__':
    with patch.object(archived, 'audit_sources', audit_sources):
        archived.run(sys.argv[1])
