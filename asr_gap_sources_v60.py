"""Exact-date evidence inventory and a bounded, preregistered CNINFO pilot.

This module never writes prices, labels, model weights or account balances.
"""
from collections import Counter
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pypdf import PdfReader
import requests

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v60_gap_sources.json'
SHANGHAI = ZoneInfo('Asia/Shanghai')
MISSING = 'EXACT_BAR_MISSING_NEEDS_SOURCE_STATUS_EVIDENCE'
ERAS = ((2013, 2015), (2016, 2019), (2020, 2023), (2024, 2026))


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    with Path(path).open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write('\n')


def missing_dates(rows):
    result = sorted({(r['symbol'], r['exact_benchmark_date']) for r in rows if r['leg_status'] == MISSING})
    for symbol, day in result:
        check(bool(re.fullmatch(r'(sh|sz)\d{6}', symbol)), 'Invalid security identity')
        check(date.fromisoformat(day).isoformat() == day, 'Invalid exact date')
    return result


def existing_matches(tasks, review):
    return [dict(symbol=s, exact_date=d, interval=i) for s, d in tasks for i in review['intervals']
            if s == i['symbol'] and i['start_date'] <= d < i['resume_date']]


def pilot_tasks(tasks, reviewed):
    known = {(r['symbol'], r['exact_date']) for r in reviewed}
    result = []
    # No model name, score, return or document content enters selection or order.
    for lo, hi in ERAS:
        for exchange in ('sh', 'sz'):
            eligible = [(s, d) for s, d in tasks if s.startswith(exchange) and lo <= int(d[:4]) <= hi
                        and (s, d) not in known]
            if eligible:
                symbol, day = min(eligible, key=lambda x: (x[1], x[0]))
                result.append(dict(symbol=symbol, exact_date=day, era=[lo, hi], exchange=exchange,
                                   query_start=(date.fromisoformat(day)-timedelta(days=45)).isoformat(),
                                   query_end=(date.fromisoformat(day)+timedelta(days=45)).isoformat()))
    return result


def published_date(milliseconds):
    check(type(milliseconds) is int and milliseconds > 0, 'Invalid announcement clock')
    return datetime.fromtimestamp(milliseconds / 1000, timezone.utc).astimezone(SHANGHAI).date().isoformat()


def checked_page(payload, task, page, total=None, seen=()):
    count = payload.get('totalAnnouncement')
    check(type(count) is int and count >= 0, 'Invalid directory count')
    check(total is None or count == total, 'Directory count changed between pages')
    rows = payload.get('announcements')
    if count == 0 and rows is None:
        rows = []
    check(isinstance(rows, list), 'Missing announcement page')
    check(len(rows) == min(30, max(0, count - (page-1)*30)), 'Incomplete directory page')
    result, ids = [], set(seen)
    for row in rows:
        check(row.get('secCode') == task['symbol'][2:], 'Directory security mismatch')
        ident = row.get('announcementId')
        check(isinstance(ident, str) and ident.isdigit() and ident not in ids, 'Duplicate/invalid announcement ID')
        ids.add(ident)
        day = published_date(row.get('announcementTime'))
        check(task['query_start'] <= day <= task['query_end'], 'Announcement outside requested dates')
        title, adjunct = row.get('announcementTitle'), row.get('adjunctUrl')
        check(isinstance(title, str) and bool(title), 'Invalid title')
        check(isinstance(adjunct, str) and adjunct.startswith('finalpage/') and '..' not in adjunct
              and not urlsplit(adjunct).scheme and not urlsplit(adjunct).netloc, 'Invalid primary PDF path')
        result.append(dict(symbol=task['symbol'], exact_date=task['exact_date'], announcement_id=ident,
                           announcement_time_ms=row['announcementTime'], published_date=day, title=title,
                           url='https://static.cninfo.com.cn/'+adjunct))
    return count, result


def pdf_selected(title):
    return any(word in title for word in ('停牌', '复牌', '恢复交易', '更正', '补充', '修订'))


def restricted(status, body):
    if status in (401, 403, 429):
        return 'HTTP_ACCESS_OR_RATE_RESTRICTION_'+str(status)
    text = body[:16000].lower()
    if any(marker in text for marker in (b'waf.tencent.com/501page.html', b'captcha',
                                        '访问验证'.encode(), '安全验证'.encode(), '验证码'.encode())):
        return 'VALIDATION_RESPONSE'
    return None


class PilotHTTP:
    def __init__(self, directory, maximum, transport=requests.request):
        self.directory, self.maximum, self.transport = Path(directory), maximum, transport
        self.calls, self.last_started, self.stopped = 0, None, None

    def request(self, method, url, data=None):
        check(not self.stopped, 'Collector already stopped: '+str(self.stopped))
        check(self.calls < self.maximum, 'Request budget exhausted')
        check(urlsplit(url).hostname in ('www.cninfo.com.cn', 'static.cninfo.com.cn'), 'Unapproved host')
        check(urlsplit(url).scheme == 'https' and method in ('GET', 'POST'), 'Invalid request')
        if self.last_started is not None:
            time.sleep(max(0, 1-(time.monotonic()-self.last_started)))
        self.last_started = time.monotonic()
        index = self.calls
        self.calls += 1
        meta = dict(index=index, method=method, url=url, data=data,
                    started_at=datetime.now(timezone.utc).isoformat())
        try:
            response = self.transport(method, url, data=data, timeout=(5, 18), allow_redirects=False,
                                      headers={'User-Agent': 'asr-public-research/1.0',
                                               'Referer': 'https://www.cninfo.com.cn/'})
            path = self.directory/f'http{index:03d}.bin'
            with path.open('xb') as f:
                f.write(response.content)
            meta.update(file=str(path.relative_to(ROOT)), sha256=sha(path), status=response.status_code,
                        final_url=response.url, http_date=response.headers.get('Date'),
                        content_type=response.headers.get('Content-Type'))
            reason = restricted(response.status_code, response.content)
            check(not reason, reason or 'Access restriction')
            check(200 <= response.status_code < 300, 'Non-success response; redirects not followed')
            return response.content, meta
        except Exception as exc:
            self.stopped = type(exc).__name__+': '+str(exc)[:500]
            meta['error'] = self.stopped
            raise
        finally:
            meta['finished_at'] = datetime.now(timezone.utc).isoformat()
            write_json(self.directory/f'http{index:03d}.json', meta)


def load_spec():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    check(bool(commit), 'Protocol must be committed before collection')
    for file in (SPEC, 'asr_gap_sources_v60.py', 'test_gap_sources_v60.py'):
        check((ROOT/file).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+file], cwd=ROOT),
              'Collection implementation differs from registration')
    spec = json.loads((ROOT/SPEC).read_text())
    for file, expected in spec['inputs_sha256'].items():
        check(sha(ROOT/file) == expected, 'Frozen evidence changed: '+file)
    return spec, commit


def collect():
    spec, commit = load_spec()
    out, raw = ROOT/spec['output'], ROOT/spec['raw_output']
    out.mkdir(exist_ok=False)
    raw.mkdir(parents=True, exist_ok=False)
    tasks = missing_dates(list(csv.DictReader((ROOT/spec['queue']).open())))
    review = json.loads((ROOT/spec['existing_review']).read_text())
    matched = existing_matches(tasks, review)
    pilot = pilot_tasks(tasks, matched)
    check(pilot == spec['pilot'], 'Pilot identity changed')
    stockmap = json.loads((ROOT/spec['stock_map']).read_text())['stockList']
    orgs = {r['code']: r['orgId'] for r in stockmap}
    write_json(out/'prior_interval_matches.json', matched)
    http = PilotHTTP(raw, spec['maximum_requests'])
    catalogs, documents, pdf_cache = [], [], {}
    for task in pilot:
        catalog = dict(**task, directory_complete=False, total=None, rows=[], pages=[])
        catalogs.append(catalog)
        if http.stopped:
            catalog['error'] = 'UNATTEMPTED_AFTER_SOURCE_STOP'
            continue
        try:
            check(task['symbol'][2:] in orgs, 'No exact-code organization mapping')
            total = None
            for page in range(1, spec['max_pages_per_task']+1):
                form = dict(pageNum=str(page), pageSize='30', column='szse', tabName='fulltext', plate='',
                            stock=task['symbol'][2:]+','+orgs[task['symbol'][2:]], searchkey='', secid='',
                            category='', trade='', seDate=task['query_start']+'~'+task['query_end'],
                            sortName='time', sortType='asc', isHLtitle='true')
                body, receipt = http.request('POST', spec['endpoint'], form)
                catalog['pages'].append(receipt)
                total, rows = checked_page(json.loads(body), task, page, total,
                                           [r['announcement_id'] for r in catalog['rows']])
                catalog['total'] = total
                catalog['rows'].extend(rows)
                if len(catalog['rows']) == total:
                    catalog['directory_complete'] = True
                    break
            check(catalog['directory_complete'], 'Directory pagination cap reached')
        except Exception as exc:
            catalog['error'] = type(exc).__name__+': '+str(exc)[:500]
            # Schema/identity failures also stop this finite pilot, without changing request identity.
            http.stopped = http.stopped or catalog['error']
    for catalog in catalogs:
        for row in sorted(catalog['rows'], key=lambda r: (r['announcement_time_ms'], r['announcement_id'])):
            if not pdf_selected(row['title']):
                continue
            doc = dict(row, directory_complete=catalog['directory_complete'])
            documents.append(doc)
            if row['url'] in pdf_cache:
                doc.update(pdf_cache[row['url']])
                continue
            if http.stopped or len(pdf_cache) >= spec['maximum_pdf_documents'] or http.calls >= http.maximum:
                doc['error'] = 'UNATTEMPTED_SOURCE_STOP_OR_BUDGET'
                continue
            try:
                body, receipt = http.request('GET', row['url'])
                doc['receipt'] = receipt
                check(body.startswith(b'%PDF-'), 'Source is not a PDF')
                reader = PdfReader(io.BytesIO(body))
                pages = [dict(page=i+1, text=p.extract_text() or '') for i, p in enumerate(reader.pages)]
                text_path = raw/(row['announcement_id']+'.pages.json')
                write_json(text_path, pages)
                evidence = dict(receipt=receipt, pages_file=str(text_path.relative_to(ROOT)),
                                pages_sha256=sha(text_path), pages=len(pages), status='PDF_PARSED_NOT_REVIEWED')
                doc.update(evidence)
                pdf_cache[row['url']] = evidence
            except Exception as exc:
                doc['error'] = type(exc).__name__+': '+str(exc)[:500]
                http.stopped = http.stopped or doc['error']
    write_json(out/'catalogs.json', catalogs)
    write_json(out/'documents.json', documents)
    summary = dict(phase='v60-exact-date-source-evidence-only', registration_commit=commit,
                   collected_at=datetime.now(timezone.utc).isoformat(), status='PAPER_ONLY_BLOCKED',
                   exact_date_tasks=len(tasks), existing_review_matches=len(matched), pilot_tasks=len(pilot),
                   complete_pilot_directories=sum(c['directory_complete'] for c in catalogs),
                   selected_document_associations=len(documents), distinct_pdfs_parsed=len(pdf_cache),
                   requests=http.calls, source_stop=http.stopped,
                   new_pdf_semantics_verified=False, new_prices=0, new_account_replays=0,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    write_json(out/'collection_summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    collect()
