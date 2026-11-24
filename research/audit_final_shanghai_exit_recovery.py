"""Validate the two narrow retries and the dated Shanghai issuer correction."""
import sys

import pandas as pd
from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write
from verify_modern_cash_batch_v270 import quote
from verify_shanghai_exit_notices import proof


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for name, digest in spec['frozen_sha256'].items():
        assert sha(name) == digest, name
    previous = read(spec['prior_audit'])
    pending = {r['symbol']:r for r in previous['assessments']
               if r['state'] in ('INCOMPLETE_ISSUER_COLLECTION', 'CONFLICTING_START_DATES')}
    closed = []
    for row in read(spec['recovered'])['records']:
        old = pending[row['symbol']]
        assert old['state'] == 'INCOMPLETE_ISSUER_COLLECTION' and row['complete']
        assert row['delisted'] == old['end_exclusive']
        seen = {}
        total = None
        for receipt in row['directories']:
            assert sha(receipt['file']) == receipt['sha256']
            source = read(receipt['file'])
            total = source['totalAnnouncement'] if total is None else total
            assert total == source['totalAnnouncement']
            for item in source['announcements']:
                assert item['secCode'] == row['symbol'][2:]
                assert item['adjunctUrl'] not in seen
                seen[item['adjunctUrl']] = item['announcementTitle']
        assert len(seen) == total
        for doc in row['documents']:
            assert sha(doc['file']) == doc['sha256']
            assert seen[doc['url'].removeprefix('https://static.cninfo.com.cn/')] == doc['title']
        verified = proof(row)
        assert verified['state'] == 'VERIFIED_PERIOD' and verified == row['assessment']
        closed.append(dict(symbol=row['symbol'], end_exclusive=row['delisted'], **verified))

    correction = spec['correction']
    symbol, effective = correction['symbol'], correction['effective_date']
    assert pending[symbol]['state'] == 'CONFLICTING_START_DATES'
    assert correction['published_date'] < effective < pending[symbol]['end_exclusive']
    file = correction['file']
    pages = PdfReader(ROOT / file).pages[:1]
    _, identity = quote(file, pages, '股票代码:600421')
    _, corrected = quote(file, pages,
        r'更正前:[^。]{0,80}2025年6月1日[^。]*。.{0,360}更正后:[^。]{0,80}2026年6月1日')
    decision = correction['termination_decision']
    _, confirms = quote(decision, PdfReader(ROOT / decision).pages[:1],
                         r'公司股票进入退市整理期的起始日为2026年6月1日')
    closed.append(dict(symbol=symbol, effective_date=effective,
        end_exclusive=pending[symbol]['end_exclusive'], identity=identity, correction=corrected,
        original_termination_decision=confirms))
    assert {r['symbol'] for r in closed} == set(pending)

    snapshot = read(spec['scoring'])
    assert sha(snapshot['scores']) == snapshot['scores_sha256']
    scores = pd.read_parquet(ROOT / snapshot['scores'], columns=['date', 'symbol'])
    changes = {}
    for item in closed:
        hits = scores.symbol.eq(item['symbol']) & scores.date.ge(item['effective_date']) & scores.date.lt(item['end_exclusive'])
        changes[item['symbol']] = int(hits.sum())
    assert sum(changes.values()) == 0
    output = ROOT / spec['report']
    write(output, dict(status='AUDITED_FINAL_SHANGHAI_RETRIES', checked_at=utcnow(),
         protocol_sha256=sha(protocol), newly_verified_periods=closed, scoring_rows_in_periods=changes))
    print(output, changes)


if __name__ == '__main__':
    run(sys.argv[1])
