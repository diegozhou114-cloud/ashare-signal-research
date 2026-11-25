"""Archive and validate all pages of the dated public distribution index."""
import json
import re

import requests

from asr_eastmoney_pairs_v78 import utcnow, write_json
from asr_signal_audit_v87 import ROOT, path, read, sha

URL = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
PAGE_SIZE = 100


def parameters(start, end, page):
    return dict(sortColumns='EX_DIVIDEND_DATE,SECUCODE,REPORT_DATE', sortTypes='1,1,1',
                pageSize=str(PAGE_SIZE), pageNumber=str(page), reportName='RPT_SHAREBONUS_DET',
                columns='ALL', source='WEB', client='WEB',
                filter=f"(EX_DIVIDEND_DATE>='{start}')(EX_DIVIDEND_DATE<='{end}')")


def inspect_page(raw, page):
    payload = json.loads(raw)
    if (page == 1 and payload.get('success') is False and str(payload.get('code')) == '9201'
            and payload.get('message') == '返回数据为空' and payload.get('result') is None):
        return 0, 1, []
    if payload.get('success') is not True:
        raise ValueError('Unrecognized distribution index response')
    result = payload['result']
    count, pages, rows = result['count'], result['pages'], result['data']
    if (type(count) is not int or count <= 0 or pages != (count + PAGE_SIZE-1)//PAGE_SIZE
            or page > pages or len(rows) != min(PAGE_SIZE, count - (page-1)*PAGE_SIZE)):
        raise ValueError('Incomplete distribution index page')
    return count, pages, rows


def capture(start, end, directory, *, fetch=True):
    root = path(directory)
    if fetch:
        root.mkdir(parents=True, exist_ok=True)
    output, result_file = root/'normalized.json', root/'receipt.json'
    assert start <= end
    count = pages = None
    page, rows, keys, raw_files = 1, [], set(), []
    while pages is None or page <= pages:
        raw = root/f'page_{page}.json'
        receipt = root/f'page_{page}_receipt.json'
        params = parameters(start, end, page)
        if not raw.exists() and not receipt.exists() and fetch and not result_file.exists():
            response = requests.get(URL, params=params, timeout=(3,5), allow_redirects=False)
            if response.status_code != 200:
                raise ValueError(f'Distribution index HTTP {response.status_code} on page {page}')
            inspect_page(response.content, page)
            with raw.open('xb') as handle:
                handle.write(response.content)
            write_json(receipt, dict(url=URL, params=params, status=200, retrieved_at=utcnow(),
                                    raw_sha256=sha(raw), http_date=response.headers.get('Date')))
        proof = read(receipt)
        assert proof['url'] == URL and proof['params'] == params and proof['status'] == 200
        assert sha(raw) == proof['raw_sha256']
        observed_count, observed_pages, part = inspect_page(raw.read_bytes(), page)
        if count is not None and (count, pages) != (observed_count, observed_pages):
            raise ValueError('Distribution index pagination changed during collection')
        count, pages = observed_count, observed_pages
        for row in part:
            code, ex = row['SECURITY_CODE'], row['EX_DIVIDEND_DATE']
            identity = ex, row['SECUCODE'], row['REPORT_DATE']
            if (not re.fullmatch(r'[0-9]{6}', code) or not start <= ex[:10] <= end
                    or identity in keys):
                raise ValueError('Invalid or overlapping distribution index row')
            keys.add(identity)
        rows.extend(part)
        raw_files.extend((raw,receipt))
        page += 1
    raw_digests = {str(f.relative_to(ROOT)): sha(f) for f in raw_files}
    normalized = dict(success=True,result=dict(count=count,pages=1,data=rows),
                      archived_source_page_count=pages)
    if not output.exists() and not result_file.exists() and fetch:
        write_json(output, normalized)
        write_json(result_file, dict(url=URL,params=parameters(start,end,1),sha256=sha(output),
                   rows=count,raw_sources=raw_digests))
    saved = read(result_file)
    assert saved == dict(url=URL,params=parameters(start,end,1),sha256=sha(output),
                         rows=count,raw_sources=raw_digests)
    assert read(output) == normalized
    return str(output.relative_to(ROOT)), str(result_file.relative_to(ROOT)), list(raw_digests)
