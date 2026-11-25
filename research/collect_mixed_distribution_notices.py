"""Archive PDF originals from a CNINFO catalogue containing legacy summaries."""
import argparse
import json
import re
from unittest.mock import patch

import audit_market_notice_record_dates as audit
from asr_eastmoney_pairs_v78 import utcnow
from asr_gap_sources_v60 import PilotHTTP, published_date
from asr_signal_audit_v87 import committed
from collect_public_distribution_notices import CATEGORY, DOCUMENT_HOST, INDEX, implementation
from run_cash_conservation_v139 import ROOT, read, sha, write


def catalogue(request, spec):
    rows, pages, identities = [], [], set()
    start, end = spec['start'], spec['end']
    total = None
    for page in range(1, spec['maximum_pages'] + 1):
        form = dict(pageNum=str(page), pageSize='30', column='szse', tabName='fulltext',
                    stock='', plate='', searchkey='', secid='', category=CATEGORY, trade='',
                    seDate=start+'~'+end, sortName='', sortType='', isHLtitle='false')
        body, receipt = request('POST', INDEX, form)
        pages.append(receipt)
        payload = json.loads(body)
        count = payload['totalAnnouncement']
        if type(count) is not int or count < 0 or (total is not None and count != total):
            raise ValueError('Invalid or unstable distribution catalogue count')
        total = count
        items = payload['announcements'] or []
        if len(items) != min(30, max(0, total-len(rows))):
            raise ValueError('Incomplete distribution catalogue page')
        for item in items:
            identifier, code = item['announcementId'], item['secCode']
            day = published_date(item['announcementTime'])
            link = item['adjunctUrl']
            prefix = r'finalpage/\d{4}-\d{2}-\d{2}/'
            if not identifier.isdigit() or identifier in identities or not re.fullmatch(r'\d{6}', code) or not start <= day <= end:
                raise ValueError('Invalid distribution catalogue identity or time')
            if re.fullmatch(prefix + identifier + r'\.[Pp][Dd][Ff]', link):
                source_format = 'PDF'
            elif re.fullmatch(prefix + r'[a-z]{1,12}' + identifier + r'\.js', link):
                source_format = 'LEGACY_SUMMARY'
            else:
                raise ValueError('Unexpected distribution document path')
            identities.add(identifier)
            rows.append(dict(announcement_id=identifier, code=code, published_date=day,
                             title=item['announcementTitle'], url=DOCUMENT_HOST+link, format=source_format))
        if len(rows) == total:
            return rows, pages
    raise ValueError('Incomplete distribution catalogue')


def archived_response(receipt, index, method, url, data=None):
    if (receipt['index'], receipt['method'], receipt['url'], receipt['final_url'], receipt['data'], receipt['status']) != (
            index, method, url, url, data, 200):
        raise ValueError('Archived request scope differs')
    file = ROOT / receipt['file']
    if sha(file) != receipt['sha256']:
        raise ValueError('Archived distribution response changed')
    return file.read_bytes(), receipt


def verified_notices(collection, spec):
    if collection['status'] != 'COMPLETE_PDF_SUBSET_OF_MIXED_CATALOGUE' or collection['failure'] is not None:
        raise ValueError('Incomplete PDF subset')
    pages = iter(collection['pages'])

    def request(method, url, form):
        return archived_response(next(pages), int(form['pageNum'])-1, method, url, form)

    rows, receipts = catalogue(request, spec)
    if list(pages) or rows != collection['rows'] or receipts != collection['pages']:
        raise ValueError('Archived catalogue does not match')
    candidates = [row for row in rows if implementation(row)]
    pdfs = [row for row in candidates if row['format'] == 'PDF']
    legacy = [row for row in candidates if row['format'] == 'LEGACY_SUMMARY']
    documents = collection['documents']
    if legacy != collection['legacy_summary_only'] or pdfs != [
            {k:v for k,v in doc.items() if k != 'response'} for doc in documents]:
        raise ValueError('Archived PDF or summary scope differs')
    if collection['requests'] != len(receipts) + len(documents):
        raise ValueError('Archived response count differs')
    for index, doc in enumerate(documents, len(receipts)):
        body, _ = archived_response(doc['response'], index, 'GET', doc['url'])
        if not body.startswith(b'%PDF'):
            raise ValueError('Expected issuer PDF')
    return rows, documents


def collect(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        if sha(file) != digest:
            raise ValueError('Changed frozen input: '+file)
    raw = ROOT / spec['data_directory'] / 'http'
    raw.mkdir(parents=True)
    http = PilotHTTP(raw, spec['maximum_pages']+spec['maximum_documents'])
    seeds = [read(file) for file in spec['original_catalogue_prefix']]
    http.calls = len(seeds)

    def request(method, url, form):
        index = int(form['pageNum']) - 1
        if index < len(seeds):
            return archived_response(seeds[index], index, method, url, form)
        return http.request(method, url, form)

    rows, pages, documents, legacy, failure = [], [], [], [], None
    try:
        rows, pages = catalogue(request, spec)
        selected = [row for row in rows if implementation(row)]
        pdfs = [row for row in selected if row['format'] == 'PDF']
        legacy = [row for row in selected if row['format'] == 'LEGACY_SUMMARY']
        if len(pdfs) > spec['maximum_documents']:
            raise ValueError('PDF scope exceeds registered ceiling')
        for row in pdfs:
            body, receipt = http.request('GET', row['url'])
            if not body.startswith(b'%PDF'):
                raise ValueError('Expected issuer PDF')
            documents.append(dict(row, response=receipt))
            if len(documents) % 50 == 0:
                print(len(documents), '/', len(pdfs), 'PDFs', flush=True)
    except (OSError, ValueError, KeyError, TypeError) as error:
        failure = dict(error_type=type(error).__name__, error=str(error))
    report = ROOT / spec['report']
    report.parent.mkdir(parents=True, exist_ok=True)
    status = 'PARTIAL_MIXED_CATALOGUE' if failure else 'COMPLETE_PDF_SUBSET_OF_MIXED_CATALOGUE'
    write(report, dict(status=status, protocol_sha256=sha(protocol), checked_at=utcnow(),
                       rows=rows, pages=pages, documents=documents, legacy_summary_only=legacy,
                       requests=http.calls, new_requests=http.calls-len(seeds), failure=failure))
    print(report, len(rows), len(documents), len(legacy), failure, flush=True)


def verify(protocol):
    with patch.object(audit, 'verified_notices', verified_notices):
        audit.run(protocol)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=('collect','verify'))
    cli.add_argument('protocol')
    args = cli.parse_args()
    {'collect':collect, 'verify':verify}[args.action](args.protocol)
