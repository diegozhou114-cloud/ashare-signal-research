"""Match Shanghai delisting periods to the issuer's published effective date."""
from datetime import date
import re
import sys
import unicodedata
from urllib.parse import urlparse

import pandas as pd
from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write
from verify_modern_cash_batch_v270 import quote


DATE = r'(\d{4})年(\d{1,2})月(\d{1,2})日'
START = re.compile(
    rf'(?:(?:股票|A股)(?:将|自|将自)?(?:于|自){DATE}(?:起|复牌|并|后)*进入退市整理期'
    rf'|退市整理期(?:交易)?(?:的)?(?:交易)?起始日(?:为|是){DATE})')


def proof(row):
    clocks, evidence = set(), []
    code = row['symbol'][2:]
    for document in row['documents']:
        if not re.search(r'进入退市整理期.{0,6}(?:公告|安排)|退市整理期交易安排', document['title']):
            continue
        url = urlparse(document['url'])
        assert url.hostname == 'static.cninfo.com.cn'
        published = url.path.split('/')[-2]
        file = document['file']
        pages = PdfReader(ROOT / file).pages[:7]
        try:
            _, identity = quote(file, pages[:1], rf'(?:证券|股票|A股)代码[:：]?{code}')
        except ValueError:
            continue
        for index, page in enumerate(pages, 1):
            text = ''.join(unicodedata.normalize('NFKC', page.extract_text() or '').split())
            for match in START.finditer(text):
                parts = [int(value) for value in match.groups() if value is not None]
                try:
                    effective = date(*parts).isoformat()
                except ValueError:
                    continue
                clocks.add(effective)
                if published < effective < row['delisted']:
                    _, passage = quote(file, [page], re.escape(match[0]))
                    passage['page'] = index
                    evidence.append(dict(effective_date=effective, published_date=published,
                                         source=document, code=identity, start=passage))
    if len(clocks) > 1:
        return dict(state='CONFLICTING_START_DATES', observed=sorted(clocks))
    if not evidence:
        return dict(state='NO_AFFIRMATIVE_PRE_EFFECTIVE_START')
    selected = min(evidence, key=lambda item:(item['published_date'], item['source']['url']))
    return dict(state='VERIFIED_PERIOD', **selected)


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    archive = read(spec['collection'])
    master = pd.read_csv(ROOT / spec['master'], dtype=str)
    public = master[master.source_table.eq('sh_delisted_raw')
                    & master.delisting_date.between('2013-01-01', '2026-10-23')]
    identities = [(r.symbol, r.delisting_date) for r in public.itertuples()]
    assert identities == [(r['symbol'], r['delisted']) for r in archive['records']]
    assert sha(spec['master']) == archive['roster_sha256']
    assessments = []
    for row in archive['records']:
        links = set()
        for page in row['directories']:
            assert sha(page['file']) == page['sha256']
            raw = read(page['file'])
            assert all(item['secCode'] == row['symbol'][2:] for item in raw['announcements'] or [])
            links.update(item['adjunctUrl'] for item in raw['announcements'] or [])
        for document in row['documents']:
            assert sha(document['file']) == document['sha256']
            assert urlparse(document['url']).path.lstrip('/') in links
        status = proof(row) if row['complete'] else dict(state='INCOMPLETE_ISSUER_COLLECTION')
        assessments.append(dict(symbol=row['symbol'], end_exclusive=row['delisted'], **status))
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True, exist_ok=True)
    write(output, dict(status='AUDITED_SHANGHAI_RETIREMENT_PERIOD_STARTS', checked_at=utcnow(),
          protocol_sha256=sha(protocol), scope=len(identities), assessments=assessments,
          qualified_historical_universe=False))
    print(output, pd.Series([r['state'] for r in assessments]).value_counts().to_dict())


if __name__ == '__main__':
    run(sys.argv[1])
