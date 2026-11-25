"""Read independently published A-share record dates from whole-market archives."""
from collections import Counter, defaultdict
import re
import sys
from unittest.mock import patch

import pandas as pd
from pypdf.errors import PdfReadError

from asr_eastmoney_pairs_v78 import utcnow
from asr_signal_audit_v87 import committed
from collect_public_distribution_notices import catalogue, implementation
from review_common_cohort_record_dates import PRINTED_DATE, TOPICS, CORRECTIONS, dates_from_pdf
import review_common_cohort_record_dates as parser
from run_cash_conservation_v139 import ROOT, read, sha, write


SEPARATOR = r'(?:[(]星期[一二三四五六日天][)])?(?:[。.;；,，●▪]|[(][一二三四五][)]|[1-9]、){0,4}'
ADJACENT_DATES = re.compile(
    r'股权登记日(?:为)?[:：]?(?P<record>'+PRINTED_DATE+r')'+SEPARATOR
    +r'(?:除权[(](?:除)?息[)]日|除息日|除权除息日)(?:为)?[:：]?(?P<ex>'+PRINTED_DATE+r')')


def verified_notices(collection, spec, *, allow_partial=False):
    complete = collection['status'] == 'COMPLETE_PUBLIC_NOTICE_SCOPE'
    assert (complete and collection['failure'] is None) or (
        allow_partial and collection['status'] == 'PARTIAL_PUBLIC_NOTICE_SCOPE')
    archive = iter(collection['pages'])

    class ArchivedCatalogue:
        def request(self, method, url, form):
            row = next(archive)
            assert (row['method'], row['url'], row['data'], row['status']) == (method, url, form, 200)
            assert sha(row['file']) == row['sha256']
            return (ROOT / row['file']).read_bytes(), row

    rows, pages = catalogue(ArchivedCatalogue(), spec['start'], spec['end'], spec['maximum_pages'])
    assert not list(archive) and rows == collection['rows'] and pages == collection['pages']
    records = collection['documents']
    selected = [row for row in rows if implementation(row)]
    assert [{k: v for k, v in doc.items() if k != 'response'} for doc in records] == selected[:len(records)]
    if complete:
        assert len(records) == len(selected) and collection['requests'] == len(pages) + len(records)
    else:
        assert len(records) < len(selected) and collection['requests'] == len(pages) + len(records) + 1
    for order, doc in enumerate(records, len(pages)):
        receipt = doc['response']
        assert receipt['index'] == order and receipt['method'] == 'GET' and receipt['status'] == 200
        assert receipt['url'] == receipt['final_url'] == doc['url'] and sha(receipt['file']) == receipt['sha256']
    return rows, records


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    collection_spec = read(spec['collection_protocol'])
    collection = read(spec.get('collection_report', collection_spec['report']))
    assert collection['protocol_sha256'] == sha(spec['collection_protocol'])
    rows, documents = verified_notices(collection, collection_spec)
    calendar = pd.read_csv(ROOT / spec['calendar'], usecols=['date']).date.tolist()
    next_session = dict(zip(calendar[:-1], calendar[1:], strict=True))
    notices = defaultdict(list)
    for row in rows:
        notices[row['code']].append(row)
    verified, failures = defaultdict(list), Counter()
    for doc in documents:
        code, publication = doc['code'], doc['published_date']
        if not re.fullmatch(r'(?:60[0135]|00[0123])[0-9]{3}', code):
            continue
        symbol = ('sh' if code.startswith('6') else 'sz') + code
        if any(row['published_date'] >= publication and row['announcement_id'] != doc['announcement_id']
               and any(word in row['title'] for word in CORRECTIONS)
               and any(word in row['title'] for word in TOPICS) for row in notices[code]):
            failures['POTENTIALLY_CORRECTED'] += 1
            continue
        file = doc['response']['file']
        try:
            with patch.object(parser, 'PAIRS', [*parser.PAIRS, ADJACENT_DATES]):
                identity, pairs, scopes = dates_from_pdf(file, symbol)
        except (PdfReadError, ValueError):
            failures['UNREADABLE_ISSUER_PDF'] += 1
            continue
        if identity is None or len(pairs) != 1:
            failures['NO_UNIQUE_IDENTITY_AND_PRINTED_PAIR'] += 1
            continue
        (record, ex), refs = next(iter(pairs.items()))
        if not publication <= record or next_session.get(record) != ex or scopes.difference({record}):
            failures['CONFLICTING_DATES_OR_SESSION_CLOCK'] += 1
            continue
        verified[symbol, ex].append(dict(symbol=symbol, record_date=record, ex_date=ex,
            event_key=symbol+':'+ex, event_id='v292_'+symbol+'_'+ex,
            primary=file, source_sha256=doc['response']['sha256'], identity=identity, date_spans=refs,
            announcement_id=doc['announcement_id']))
    accepted = [items[0] for items in verified.values() if len(items) == 1]
    failures['MULTIPLE_DISTINCT_ANNOUNCEMENTS'] = sum(len(items) for items in verified.values() if len(items) > 1)
    output = ROOT / spec['report']
    output.parent.mkdir(parents=True, exist_ok=True)
    write(output, dict(status='PASS_A_SHARE_PRIMARY_RECORD_DATES', checked_at=utcnow(),
                       protocol_sha256=sha(protocol), source_documents=len(documents),
                       accepted_events=sorted(accepted, key=lambda item: item['event_key']),
                       withheld_counts=dict(failures), share_terms_verified=False))
    print(len(accepted), 'issuer date pairs', dict(failures), flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
