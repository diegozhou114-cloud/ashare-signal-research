"""Archive a complete market-wide CNINFO distribution catalogue and implementation PDFs."""
import json
import re
import sys

from asr_eastmoney_pairs_v78 import utcnow
from asr_gap_sources_v60 import PilotHTTP, published_date
from asr_signal_audit_v87 import committed
from run_cash_conservation_v139 import ROOT, read, sha, write


INDEX = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
DOCUMENT_HOST = 'https://static.cninfo.com.cn/'
CATEGORY = 'category_qyfpxzcs_szsh'


def catalogue(http, start, end, maximum_pages):
    rows, pages, total, seen = [], [], None, set()
    for page in range(1, maximum_pages + 1):
        form = dict(pageNum=str(page), pageSize='30', column='szse', tabName='fulltext', stock='',
                    plate='', searchkey='', secid='', category=CATEGORY, trade='', seDate=start+'~'+end,
                    sortName='', sortType='', isHLtitle='false')
        body, receipt = http.request('POST', INDEX, form)
        pages.append(receipt)
        payload = json.loads(body)
        count = payload['totalAnnouncement']
        if type(count) is not int or count < 0 or (total is not None and count != total):
            raise ValueError('Invalid or unstable market-wide directory count')
        total = count
        items = payload['announcements'] or []
        if len(items) != min(30, max(0, total - 30 * (page - 1))):
            raise ValueError('Incomplete CNINFO directory page')
        for item in items:
            identifier, code = item['announcementId'], item['secCode']
            day = published_date(item['announcementTime'])
            info = item['adjunctUrl']
            if (identifier in seen or not identifier.isdigit() or not re.fullmatch(r'[0-9]{6}', code)
                    or not start <= day <= end
                    or not re.fullmatch(r'finalpage/[0-9]{4}-[0-9]{2}-[0-9]{2}/' + identifier + r'\.[Pp][Dd][Ff]', info)):
                raise ValueError('Unexpected CNINFO identity, clock, or document path')
            seen.add(identifier)
            rows.append(dict(announcement_id=identifier, code=code, published_date=day,
                             title=item['announcementTitle'], url=DOCUMENT_HOST+info))
        if len(rows) == total:
            return rows, pages
    raise ValueError('Incomplete market-wide CNINFO catalogue')


def implementation(row):
    title = row['title']
    return '实施' in title and any(word in title for word in ('分派', '分配', '分红', '派息', '转增'))


def run(protocol):
    committed(protocol)
    spec = read(protocol)
    for file, digest in spec['frozen_sha256'].items():
        assert sha(file) == digest, file
    output = ROOT / spec['data_directory']
    raw = output / 'http'
    raw.mkdir(parents=True, exist_ok=False)
    http = PilotHTTP(raw, spec['maximum_pages'] + spec['maximum_documents'])
    rows, pages, documents, failure = [], [], [], None
    try:
        rows, pages = catalogue(http, spec['start'], spec['end'], spec['maximum_pages'])
        selected = [row for row in rows if implementation(row)]
        if len(selected) > spec['maximum_documents']:
            raise ValueError('Document count exceeds registered public collection scope')
        for row in selected:
            body, receipt = http.request('GET', row['url'])
            if not body.startswith(b'%PDF'):
                raise ValueError('Expected issuer PDF')
            documents.append(dict(row, response=receipt))
            if len(documents) % 20 == 0:
                print(len(documents), '/', len(selected), 'documents', flush=True)
    except (OSError, ValueError, KeyError, TypeError) as error:
        failure = dict(error_type=type(error).__name__, error=str(error))
    report = ROOT / spec['report']
    report.parent.mkdir(parents=True)
    write(report, dict(status='COMPLETE_PUBLIC_NOTICE_SCOPE' if failure is None else 'PARTIAL_PUBLIC_NOTICE_SCOPE',
        protocol_sha256=sha(protocol), checked_at=utcnow(), rows=rows, pages=pages, documents=documents,
        requests=http.calls, failure=failure))
    print(report, len(rows), len(documents), failure, flush=True)


if __name__ == '__main__':
    run(sys.argv[1])
