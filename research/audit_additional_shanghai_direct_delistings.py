"""Verify explicit issuer-specific direct-delisting clauses and removal dates."""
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
    former = read(spec['prior_audit'])
    remaining = set(former['still_unresolved'])
    affirmations = []
    for item in spec['documents']:
        symbol, file = item['symbol'], item['file']
        assert symbol in remaining
        url = urlparse(item['url'])
        assert url.hostname == 'static.cninfo.com.cn'
        assert url.path.split('/')[-2] < item['delisted']
        pages = PdfReader(ROOT / file).pages[:4]
        date_pattern, _ = date_patterns(item['delisted'])
        _, identity = quote(file, pages[:1], rf'(?:证券|股票|A股)代码:{symbol[2:]}')
        _, no_period = quote(file, pages, item['direct_clause'])
        _, final = quote(file, pages, rf'(?:摘牌日期:|终止上市暨摘牌日为|将在){date_pattern}')
        affirmations.append(dict(symbol=symbol, delisted=item['delisted'], url=item['url'],
                                 identity=identity, no_retirement_period=no_period, removal_day=final))
        remaining.remove(symbol)
    output = ROOT / spec['report']
    write(output, dict(status='AUDITED_ADDITIONAL_EXPLICIT_NO_RETIREMENT_PERIOD',
         checked_at=utcnow(), protocol_sha256=sha(protocol), affirmations=affirmations,
         still_unresolved=sorted(remaining), creates_new_historical_exclusion_intervals=False))
    print(output, len(affirmations), len(remaining))


if __name__ == '__main__':
    run(sys.argv[1])
