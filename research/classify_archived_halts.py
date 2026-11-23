"""Bind affirmative archived issuer halt intervals to the original zero-fill ledger."""
from collections import Counter
from decimal import Decimal
import gzip
import json
import re
import sys

import pandas as pd
from pypdf import PdfReader

from asr_bulk_entry_v104a import batch_classify
from asr_eastmoney_pairs_v78 import utcnow
from asr_inherited_pauses_v96 import classify as classify_sells, pause_on
from asr_net_cohorts_v94 import BoundedFrames, common_comparisons
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, current_cases, read, sha, write


def audit_sources(spec, calendar):
    documents = {}
    for packet in spec['issuer_receipts']:
        for row in read(packet)['results']:
            if row['ok']:
                source = row['response']
                assert source['http_status'] == 200 and sha(source['file']) == source['sha256']
                documents[row['announcement_id']] = source
    frames = BoundedFrames()
    facts, evidence = [], {}
    for item in spec['halt_intervals']:
        symbol = item['symbol']
        start, resume = (pd.Timestamp(item[field]) for field in ('start_date', 'end_date'))
        assert start < resume and start in calendar and resume in calendar
        window = frames[symbol].loc[(frames[symbol].index >= start) & (frames[symbol].index < resume)]
        assert window.empty or window.raw_open.isna().all()
        assert frames[symbol].at[resume, 'raw_open'] > 0
        quotes = {}
        for role in ('start', 'resume'):
            check = item[role]
            original = documents[check['announcement_id']]
            pdf = PdfReader(ROOT / original['file'])
            header = re.sub(r'\s+', '', pdf.pages[0].extract_text())[:400]
            assert re.search(r'(?:证券|股票)代码[：:]' + symbol[2:], header)
            page = pdf.pages[check['page'] - 1].extract_text()
            compact = re.sub(r'\s+', '', page)
            match = re.search(check['pattern'], compact)
            assert match is not None, (symbol, role)
            clock = start if role == 'start' else resume
            assert f'{clock.year}年{clock.month}月{clock.day}日' in match[0]
            if role == 'start':
                assert '开市起停牌' in match[0] or ('停牌一天' in match[0]
                                                       and calendar.get_loc(resume) == calendar.get_loc(start) + 1)
            else:
                assert '开市起复牌' in match[0] and not re.search('预计|不晚于|最迟|争取|力争', match[0])
            quotes[role] = dict(file=original['file'], sha256=original['sha256'], page=check['page'],
                               compact_start=match.start(), compact_end=match.end(), quote=match[0])
        identity = 'CNINFO-' + symbol + '-' + start.date().isoformat()
        fact = dict(fact_id=identity, symbol=symbol, start_date=start.date().isoformat(), start_precision='OPEN',
                    end_date=resume.date().isoformat(), end_kind='RESUMPTION_EXCLUSIVE')
        facts.append(fact)
        evidence[identity] = quotes
    return facts, evidence


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    calendar = pd.DatetimeIndex(pd.read_csv(ROOT / spec['calendar'], usecols=['date'], parse_dates=['date']).date)
    facts, evidence = audit_sources(spec, calendar)
    symbols = {fact['symbol'] for fact in facts}
    merged, checks = [], []
    for detail, parent, source_hash, parent_hash, kind in current_cases(spec):
        old = parent['result']
        gaps = [gap for gap in old.get('unknown_execution_inputs', []) if gap['symbol'] in symbols]
        results, buy, sell = old, [], []
        if gaps:
            buy_facts = {}
            for gap in gaps:
                fact = pause_on(facts, gap['symbol'], gap['date'])
                if fact:
                    buy_facts[gap['symbol'], gap['date']] = dict(symbol=gap['symbol'],
                        exact_opening_date=gap['date'], fact_id=fact['fact_id'])
            results, buy = batch_classify(dict(detail, result=old), list(buy_facts.values()))
            results, sell = classify_sells(dict(detail, result=results), facts, calendar)
        if sell or buy:
            assert old['net_pnl_cny'] is None
            if results['net_pnl_cny'] is not None:
                assert Decimal(results['net_pnl_cny']) == Decimal(old['end_cash_cny']) - Decimal(200000)
            checks.append(dict(signal=old['signal_date'], model=old['model'], bps=old['slippage_bps'],
                               net_pnl_cny=results['net_pnl_cny'], unresolved=len(results['unknown_execution_inputs']),
                               buy_explanations=buy, sell_explanations=sell))
        else:
            assert results == old
        merged.append(dict(result=results, economic_source_kind=kind, economic_case_line_sha256=source_hash,
                           parent_classification_line_sha256=parent_hash))
    cases = [row['result'] for row in merged]
    assert len(cases) == 6030
    totals = Counter('immature' if row['state'] == 'IMMATURE_H5_AT_FROZEN_END' else
        'resolved' if row['net_return'] is not None else 'unresolved_mature' for row in cases)
    data, report = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    data.mkdir(parents=True)
    report.mkdir(parents=True)
    target = data / 'classifications.jsonl.gz'
    with target.open('xb') as raw, gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as stream:
        for row in merged:
            stream.write((json.dumps(row, ensure_ascii=False, separators=(',', ':')) + '\n').encode())
    newly = totals['resolved'] - read(spec['parent_audit'])['totals']['resolved']
    write(report / 'verification.json', dict(status='PASS_ISSUER_HALT_WINDOWS_AND_ORIGINAL_ORDERS',
        checked_at=utcnow(), protocol_sha256=sha(protocol), facts=facts, evidence=evidence,
        totals=dict(totals), newly_resolved=newly, checks=checks, comparisons=common_comparisons(cases),
        classifications_sha256=sha(target), new_fills=0, qualified_win_rate=None))
    print(dict(totals=totals, cases_with_explanations=len(checks), newly_resolved=newly))


if __name__ == '__main__':
    run(sys.argv[1])
