"""Identify Shanghai issuer notices that explicitly waive the delisting period."""
import re
import sys
from urllib.parse import urlparse

from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write
from verify_archived_record_dates_v267 import date_patterns
from verify_modern_cash_batch_v270 import quote


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    sources = read(spec['collection'])
    audited = read(spec['period_audit'])
    assert audited['status'] == 'AUDITED_SHANGHAI_RETIREMENT_PERIOD_STARTS'
    pending = {r['symbol'] for r in audited['assessments'] if r['state'] == 'NO_AFFIRMATIVE_PRE_EFFECTIVE_START'}
    waived, unconfirmed = [], []
    for row in sources['records']:
        symbol = row['symbol']
        if symbol not in pending:
            continue
        assert row['complete']
        day, _ = date_patterns(row['delisted'])
        accepted = []
        for document in row['documents']:
            if not any(word in document['title'] for word in ('终止上市暨', '终止上市的公告', '终止上市决定')):
                continue
            if re.search(r'风险提示|可能|拟终止', document['title']):
                continue
            url = urlparse(document['url'])
            assert url.hostname == 'static.cninfo.com.cn'
            published = url.path.split('/')[-2]
            if published > row['delisted']:
                continue
            file = document['file']
            assert sha(file) == document['sha256']
            pages = PdfReader(ROOT / file).pages[:5]
            try:
                _, identity = quote(file, pages[:1], rf'(?:证券|股票|A股)代码[:：]?{symbol[2:]}')
                _, clause = quote(file, pages, r'(?:本公司|公司|你公司)(?:股票终止上市)?(?:股票)?'
                                   r'(?:不适用|不设置|不设|不进入)退市整理期')
                _, delisted = quote(file, pages, rf'(?:终止上市暨摘牌日(?:期)?为|摘牌日期为|于){day}'
                                    r'|终止上市暨摘牌日(?:期)?[:：]' + day)
            except ValueError:
                continue
            accepted.append(dict(url=document['url'], published=published, identity=identity,
                                 no_retirement_period=clause, removal_day=delisted))
        if accepted:
            waived.append(dict(symbol=symbol, delisted=row['delisted'],
                               source=min(accepted, key=lambda doc:(doc['published'], doc['url']))))
        else:
            unconfirmed.append(symbol)
    assert len(waived) + len(unconfirmed) == len(pending)
    result = ROOT / spec['report']
    result.parent.mkdir(parents=True, exist_ok=True)
    write(result, dict(status='AUDITED_EXPLICIT_NO_RETIREMENT_PERIOD', checked_at=utcnow(),
          protocol_sha256=sha(protocol), affirmed=waived, still_unresolved=unconfirmed,
          creates_new_historical_exclusion_intervals=False))
    print(result, len(waived), len(unconfirmed))


if __name__ == '__main__':
    run(sys.argv[1])
