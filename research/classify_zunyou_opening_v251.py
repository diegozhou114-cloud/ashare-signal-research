"""Use the issuer's affirmative one-day halt to audit preserved zero-fill orders."""
from collections import Counter
import gzip
import json
import re
import sys

import pandas as pd
from pypdf import PdfReader

from asr_bulk_entry_v104a import batch_classify
from asr_eastmoney_pairs_v78 import utcnow
from asr_inherited_pauses_v96 import classify as classify_sells
from asr_net_cohorts_v94 import BoundedFrames, common_comparisons
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, current_cases, read, sha, write


def source(spec):
    packet = read(spec['issuer_receipt'])
    receipt, = packet['results']
    assert receipt['announcement_id'] == '1225213294' and receipt['ok']
    response = receipt['response']
    name = response['file']
    assert response['http_status'] == 200 and sha(name) == response['sha256']
    page = PdfReader(ROOT / name).pages[0].extract_text()
    assert re.search(r'证券代码:\s*002207\s*证券简称:\s*准油股份', page)
    excerpt = re.search(r'公司股票于\s*2026\s*年\s*4\s*月\s*28\s*日停牌一天，并于\s*2026\s*年\s*4\s*月\s*29\s*日开市起复牌', page)
    assert excerpt and '实施“退市风险警示”特别处理' in page
    symbol, start, end = 'sz002207', '2026-04-28', '2026-04-29'
    calendar = pd.DatetimeIndex(pd.read_csv(ROOT / spec['calendar'], usecols=['date'], parse_dates=['date']).date)
    assert calendar.get_loc(end) == calendar.get_loc(start) + 1
    frame = BoundedFrames()[symbol]
    assert pd.Timestamp(start) not in frame.index
    assert frame.loc[end, 'raw_open'] > 0 and bool(frame.loc[end, 'is_st'])
    fact = dict(fact_id='CNINFO-1225213294-SZ002207-FULL-DAY', symbol=symbol,
                start_date=start, start_precision='OPEN', end_date=end, end_kind='RESUMPTION_EXCLUSIVE')
    ref = dict(source_file=name, source_sha256=sha(name), page=1, start=excerpt.start(),
               end=excerpt.end(), quote=excerpt[0])
    return fact, calendar, ref


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    fact, calendar, reference = source(spec)
    no_buy = dict(symbol=fact['symbol'], exact_opening_date=fact['start_date'], fact_id=fact['fact_id'])
    reports, data = ROOT / spec['report_directory'], ROOT / spec['data_directory']
    reports.mkdir(parents=True)
    data.mkdir(parents=True)
    merged, changes = [], []
    for detail, parent, source_hash, parent_hash, kind in current_cases(spec):
        old = parent['result']
        relevant = any(g['symbol'] == fact['symbol'] for g in old.get('unknown_execution_inputs', []))
        new, buy, sell = old, [], []
        if relevant:
            new, buy = batch_classify(dict(detail, result=old), [no_buy])
            new, sell = classify_sells(dict(detail, result=new), [fact], calendar)
        if buy or sell:
            assert old['net_return'] is None
            changes.append(dict(date=new['signal_date'], model=new['model'], cost=new['slippage_bps'],
                                net_pnl_cny=new['net_pnl_cny'], remaining=new['unknown_execution_inputs'],
                                buy_explanations=buy, sell_explanations=sell))
        else:
            assert new == old
        merged.append(dict(result=new, economic_source_kind=kind, economic_case_line_sha256=source_hash,
                           parent_classification_line_sha256=parent_hash))
    cases = [row['result'] for row in merged]
    assert len(cases) == 6030
    totals = Counter('immature' if row['state'] == 'IMMATURE_H5_AT_FROZEN_END' else
                     'resolved' if row['net_return'] is not None else 'unresolved_mature' for row in cases)
    target = data / 'classifications.jsonl.gz'
    with target.open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as archive:
        for row in merged:
            archive.write((json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode())
    report = dict(status='PASS_ISSUER_FULL_DAY_AND_ORIGINAL_ZERO_FILLS', checked_at=utcnow(),
                  protocol_sha256=sha(protocol), source=reference, totals=dict(totals),
                  newly_resolved=totals['resolved'] - read(spec['parent_audit'])['totals']['resolved'],
                  changes=changes, comparisons=common_comparisons(cases),
                  classifications_sha256=sha(target), new_fills=0, qualified_win_rate=None)
    write(reports / 'verification.json', report)
    print(dict(totals=totals, changed_cases=len(changes), newly_resolved=report['newly_resolved']))


if __name__ == '__main__':
    run(sys.argv[1])
