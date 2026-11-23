"""Read literal opening terms from pinned issuer filings and replay zero-fill classifications."""
import re
import sys
from unittest.mock import patch

import pandas as pd
from pypdf import PdfReader

from asr_net_cohorts_v94 import BoundedFrames
import classify_archived_halts as engine
from run_cash_conservation_v139 import ROOT, read, sha


def audit_sources(spec, calendar):
    sources = {}
    for packet in spec['issuer_receipts']:
        for result in read(packet)['results']:
            if result['ok']:
                receipt = result['response']
                assert receipt['http_status'] == 200 and sha(receipt['file']) == receipt['sha256']
                sources[result['announcement_id']] = receipt
    frames, facts, evidence = BoundedFrames(), [], {}
    for interval in spec['halt_intervals']:
        symbol = interval['symbol']
        start, resume = [pd.Timestamp(interval[key]) for key in ('start_date', 'end_date')]
        assert start < resume and start in calendar and resume in calendar
        quotes = frames[symbol]
        prior = quotes.loc[(quotes.index >= start) & (quotes.index < resume)]
        assert (prior.empty or prior.raw_open.isna().all()) and quotes.at[resume, 'raw_open'] > 0
        source_spans = {}
        for kind, day in [('start', start), ('resume', resume)]:
            clause = interval[kind]
            document = sources[clause['announcement_id']]
            pdf = PdfReader(ROOT / document['file'])
            assert re.search(r'(?:证券|股票)代码[：:]' + symbol[2:],
                             re.sub(r'\s+', '', pdf.pages[0].extract_text())[:400])
            page = re.sub(r'\s+', '', pdf.pages[clause['page'] - 1].extract_text())
            match = re.search(clause['pattern'], page)
            assert match and f'{day.year}年{day.month}月{day.day}日' in match[0], (symbol, kind)
            if kind == 'start':
                one_day = '停牌一天' in match[0] and calendar.get_loc(resume) == calendar.get_loc(start) + 1
                assert one_day or re.search(r'开市(?:时)?起(?:开始|继续)?停牌', match[0])
            else:
                assert '复牌' in match[0] and not re.search('预计|拟于|最迟|不晚于|力争|争取', match[0])
            source_spans[kind] = dict(source_file=document['file'], source_sha256=document['sha256'],
                                      page=clause['page'], compact_start=match.start(), compact_end=match.end(), text=match[0])
        identity = 'CNINFO-' + symbol + '-' + start.date().isoformat()
        facts.append(dict(fact_id=identity, symbol=symbol, start_date=start.date().isoformat(), start_precision='OPEN',
                          end_date=resume.date().isoformat(), end_kind='RESUMPTION_EXCLUSIVE'))
        evidence[identity] = source_spans
    return facts, evidence


if __name__ == '__main__':
    with patch.object(engine, 'audit_sources', audit_sources):
        engine.run(sys.argv[1])
