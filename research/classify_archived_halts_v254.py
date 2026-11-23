"""Recognize the literal opening-time language in Shenghong's exchange filing."""
import re
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from asr_net_cohorts_v94 import BoundedFrames
import classify_archived_halts as previous
from run_cash_conservation_v139 import ROOT, read, sha


def audit_sources(spec, calendar):
    source = previous_sources(dict(spec, halt_intervals=[
        item for item in spec['halt_intervals'] if item['symbol'] != 'sz000301']), calendar)
    facts, citations = source
    shenghong, = [item for item in spec['halt_intervals'] if item['symbol'] == 'sz000301']
    pause, resume = [pd.Timestamp(shenghong[key]) for key in ('start_date', 'end_date')]
    stock = BoundedFrames()['sz000301']
    assert calendar.get_loc(resume) == calendar.get_loc(pause) + 1
    assert pause not in stock.index and stock.at[resume, 'raw_open'] > 0
    originals = {item['announcement_id']: item['response'] for packet in spec['issuer_receipts']
                 for item in read(packet)['results'] if item['ok']}
    fact = dict(fact_id='CNINFO-sz000301-2021-12-22', symbol='sz000301', start_date='2021-12-22',
                start_precision='OPEN', end_date='2021-12-23', end_kind='RESUMPTION_EXCLUSIVE')
    proof = {}
    for role, clock in (('start', pause), ('resume', resume)):
        clause = shenghong[role]
        info = originals[clause['announcement_id']]
        assert sha(info['file']) == info['sha256'] and info['http_status'] == 200
        text = re.sub(r'\s+', '', PdfReader(ROOT / info['file']).pages[0].extract_text())
        assert '股票代码：000301' in text[:400]
        match = re.search(clause['pattern'], text)
        assert match and f'{clock.year}年{clock.month}月{clock.day}日' in match[0]
        proof[role] = dict(file=info['file'], sha256=info['sha256'], page=1, compact_start=match.start(),
                           compact_end=match.end(), quote=match[0])
    citations[fact['fact_id']] = proof
    return facts + [fact], citations


previous_sources = previous.audit_sources


if __name__ == '__main__':
    with patch.object(previous, 'audit_sources', audit_sources):
        previous.run(sys.argv[1])
