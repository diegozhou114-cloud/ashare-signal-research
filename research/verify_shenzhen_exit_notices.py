"""Bind retrospective exchange name records to notices available before effect."""
import re
import sys
from urllib.parse import urlparse

import pandas as pd
from pypdf import PdfReader

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write
from verify_archived_record_dates_v267 import date_patterns
from verify_modern_cash_batch_v270 import quote


def verify(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    events = pd.read_csv(ROOT / spec['name_events'], dtype=str)
    subset = events[events.after_name_state.eq('exit_name') & events.effective_date.between(spec['start'], spec['end'])]
    originals = read(spec['public_notices'])
    keys = ['symbol', 'effective_date', 'after_name']
    assert {tuple(row[k] for k in keys) for row in originals} == set(subset[keys].itertuples(index=False, name=None))
    accepted, unresolved = [], []
    for row in originals:
        symbol, effective, name = (row[k] for k in keys)
        day, _ = date_patterns(effective)
        punctuation = r'[:：]?'
        target = rf'(?:股票|证券)简称{punctuation}(?:由.{{0,20}}?变更为)?[“"]?{re.escape(name)}'
        accepted_notice = None
        for document in sorted(row['documents'], key=lambda item:item['url']):
            url = urlparse(document['url'])
            assert url.hostname == 'static.cninfo.com.cn'
            published = url.path.split('/')[-2]
            assert sha(document['file']) == document['sha256']
            if published >= effective or '风险提示' in document['title']:
                continue
            file = document['file']
            pages = PdfReader(ROOT / file).pages[:5]
            try:
                _, identity = quote(file, pages[:1], rf'(?:证券|股票)代码[:：]?{symbol[2:]}')
                _, clock = quote(file, pages,
                    rf'(?:(?:将于|股票于|股票自){day}(?:起|复牌并|复牌后|开市起)*进入退市整理期'
                    rf'|退市整理期[^。]{{0,20}}?(?:起始日为|开始日为){day})')
                _, caption = quote(file, pages, target)
            except (AssertionError, ValueError):
                continue
            accepted_notice = dict(symbol=symbol, effective_date=effective, name=name, published_date=published,
                                   file=file, url=document['url'], code=identity, start=clock, caption=caption)
            break
        if accepted_notice:
            accepted.append(accepted_notice)
        else:
            unresolved.append(dict(symbol=symbol, effective_date=effective, name=name))
    target = ROOT / spec['report']
    target.parent.mkdir(parents=True, exist_ok=True)
    write(target, dict(status='AUDITED_RETIREMENT_PERIOD_NOTICE_DATES', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), accepted=accepted, unresolved=unresolved,
                       source_events=len(originals), complete_historical_pool_verified=False))
    print(target, len(accepted), len(unresolved))


if __name__ == '__main__':
    verify(sys.argv[1])
