"""Validate issuer passages matched to remaining historical no-fill orders."""
import re
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from asr_net_cohorts_v94 import BoundedFrames
import classify_archived_halts as engine
from run_cash_conservation_v139 import ROOT, read, sha


def audit_sources(spec, calendar):
    originals = {}
    for packet in spec['issuer_receipts']:
        for receipt in read(packet)['results']:
            if receipt['ok']:
                response = receipt['response']
                assert response['http_status'] == 200 and sha(response['file']) == response['sha256']
                originals[receipt['announcement_id']] = response
    frames = BoundedFrames()
    facts, evidence = [], {}
    for interval in spec['halt_intervals']:
        symbol = interval['symbol']
        first, last = [pd.Timestamp(interval[name]) for name in ('start_date', 'end_date')]
        assert first in calendar and last in calendar
        exact = interval['end_kind'] == 'CONFIRMED_THROUGH_INCLUSIVE'
        assert (first == last if exact else first < last)
        frame = frames[symbol]
        window = frame.loc[(frame.index >= first) & (frame.index < last if not exact else frame.index <= last)]
        assert window.empty or window.raw_open.isna().all(), symbol
        if not exact:
            assert frame.at[last, 'raw_open'] > 0, symbol

        proof = {}
        for role, when in [('start', first), ('resume', last)][:1 if exact else 2]:
            clause = interval[role]
            doc = originals[clause['announcement_id']]
            reader = PdfReader(ROOT / doc['file'])
            header = re.sub(r'\s+', '', reader.pages[0].extract_text())[:650]
            assert re.search(r'(?:证券|股票)代码[：:]' + symbol[2:], header), symbol
            contents = re.sub(r'\s+', '', reader.pages[clause['page'] - 1].extract_text())
            found = re.search(clause['pattern'], contents)
            date = rf'{when.year}年0?{when.month}月0?{when.day}日'
            assert found and re.search(date, found[0]), (symbol, role)
            if role == 'start':
                assert '停牌' in found[0]
                if interval['start_precision'] == 'OPEN':
                    one_day = not exact and calendar.get_loc(last) == calendar.get_loc(first) + 1
                    assert ('停牌一天' in found[0] and one_day or
                            re.search(r'开(?:市|盘)(?:时)?起(?:临时|开始|继续)?停牌', found[0])), symbol
            else:
                assert '复牌' in found[0] and not re.search('预计|拟于|最迟|不晚于|力争|争取', found[0]), symbol
            proof[role] = dict(file=doc['file'], sha256=doc['sha256'], page=clause['page'],
                               compact_start=found.start(), compact_end=found.end(), quote=found[0])
        identity = f'CNINFO-{symbol}-{interval["start_date"]}'
        facts.append(dict(fact_id=identity, **{key: interval[key] for key in
                     ('symbol', 'start_date', 'end_date', 'start_precision', 'end_kind')}))
        evidence[identity] = proof
    return facts, evidence


if __name__ == '__main__':
    with patch.object(engine, 'audit_sources', audit_sources):
        engine.run(sys.argv[1])
