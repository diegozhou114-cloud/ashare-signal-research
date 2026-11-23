"""Bounded primary-notice discovery for four post-run factor diagnostics only."""
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent
SPEC = ROOT / 'research/asr_v84_issuer_terms.json'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def validate_page(body, case, page, size, previous_ids):
    """Reject partial pages, unrelated identities and out-of-window dates."""
    total = body['totalAnnouncement']
    if type(total) is not int or total < 0:
        raise ValueError('Invalid total')
    rows = body.get('announcements') or []
    if len(rows) != min(size, max(0, total - (page - 1) * size)):
        raise ValueError('Incomplete directory page')
    result = []
    ids = set(previous_ids)
    for row in rows:
        ident = str(row['announcementId'])
        day = datetime.fromtimestamp(row['announcementTime'] / 1000, timezone.utc).astimezone(
            ZoneInfo('Asia/Shanghai')).date().isoformat()
        if row['secCode'] != case['symbol'][2:] or not case['query_start'] <= day <= case['query_end']:
            raise ValueError('Wrong directory identity/date')
        if ident in ids:
            raise ValueError('Duplicate announcement')
        ids.add(ident)
        adjunct = row['adjunctUrl']
        if not re.fullmatch(r'finalpage/[0-9-]+/[0-9A-Za-z_-]+\.PDF', adjunct, re.I):
            raise ValueError('Unexpected primary document path')
        result.append(dict(symbol=case['symbol'], announcement_id=ident, published_date=day,
                           title=html.unescape(re.sub('<[^>]+>', '', row['announcementTitle'])),
                           url='https://static.cninfo.com.cn/' + adjunct, raw=row))
    return total, result


def implementation_notice(row):
    title = row['title']
    return '实施' in title and any(word in title for word in ['权益分派', '利润分配', '分红'])


def worker(directory):
    request = json.loads((directory / 'request.json').read_text())
    result = dict(started_at=datetime.now(timezone.utc).isoformat(), ok=False)
    started = time.monotonic()
    try:
        response = requests.request(request['method'], request['url'], data=request['data'],
                                    timeout=(3, 5), allow_redirects=False,
                                    headers={'User-Agent': 'Mozilla/5.0',
                                             'Referer': 'https://www.cninfo.com.cn/'})
        with (directory / 'response.bin').open('xb') as stream:
            stream.write(response.content)
        result.update(status=response.status_code, response_url=response.url,
                      response_sha256=sha(directory / 'response.bin'), bytes=len(response.content),
                      content_type=response.headers.get('Content-Type'),
                      http_date=response.headers.get('Date'), location=response.headers.get('Location'),
                      ok=response.status_code == 200)
    except requests.RequestException as error:
        result.update(error_type=type(error).__name__, error=str(error)[:600])
    result.update(seconds=time.monotonic() - started, finished_at=datetime.now(timezone.utc).isoformat())
    save(directory / 'worker_result.json', result)


class Collector:
    def __init__(self, spec, directory):
        self.spec, self.directory = spec, directory
        self.calls, self.unavailable = [], {}

    def request(self, name, method, url, data=None):
        host = urlparse(url).hostname
        if urlparse(url).scheme != 'https' or host not in self.spec['hosts']:
            raise ValueError('Unregistered source')
        if host in self.unavailable:
            raise ValueError('Same-batch source circuit open: ' + self.unavailable[host])
        if len(self.calls) >= self.spec['maximum_http_requests']:
            raise ValueError('New investigation HTTP budget exhausted')
        directory = self.directory / 'http' / f'{len(self.calls) + 1:02d}_{name}'
        directory.mkdir(parents=True, exist_ok=False)
        request = dict(method=method, url=url, data=data,
                       started_at=datetime.now(timezone.utc).isoformat())
        save(directory / 'request.json', request)
        deadline = self.spec['pdf_hard_deadline_seconds' if name.startswith('pdf_') else 'query_hard_deadline_seconds']
        with (directory / 'worker.log').open('xb') as log:
            process = subprocess.Popen([sys.executable, str(Path(__file__)), 'worker', str(directory)],
                                       stdout=log, stderr=subprocess.STDOUT)
            try:
                process.wait(timeout=deadline)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                self.unavailable[host] = 'HARD_DEADLINE'
        result_path = directory / 'worker_result.json'
        result = json.loads(result_path.read_text()) if result_path.exists() else dict(
            ok=False, error_type=self.unavailable.get(host, 'WORKER_EXIT'))
        result.update(directory=str(directory.relative_to(ROOT)), child_reaped=process.poll() is not None,
                      request_sha256=sha(directory / 'request.json'))
        if not result['ok']:
            self.unavailable[host] = result.get('error_type', 'HTTP_' + str(result.get('status')))
        save(directory / 'result.json', result)
        self.calls.append(result)
        print('HTTP', len(self.calls), name, result.get('status'), result.get('error_type'), flush=True)
        if not result['ok']:
            raise ValueError('Source request failed: ' + str(result))
        return directory / 'response.bin'


def run():
    spec = json.loads(SPEC.read_text())
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(SPEC.relative_to(ROOT))],
                                     cwd=ROOT, text=True).strip()
    if SPEC.read_bytes() != subprocess.check_output(['git', 'show', commit + ':' + str(SPEC.relative_to(ROOT))], cwd=ROOT):
        raise ValueError('Registration changed')
    for name, digest in spec['frozen_sha256'].items():
        if sha(ROOT / name) != digest:
            raise ValueError('Registered input changed: ' + name)
    data, report = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    data.mkdir(parents=True, exist_ok=False)
    report.mkdir(parents=True, exist_ok=True)
    collector = Collector(spec, data)
    cases, documents = [], []
    for case in spec['cases']:
        item = dict(case, complete=False, announcements=[])
        try:
            rows, total = [], None
            for page in range(1, spec['maximum_pages_per_case'] + 1):
                payload = dict(pageNum=str(page), pageSize=str(spec['page_size']),
                               column='szse' if case['symbol'].startswith('sz') else 'sse',
                               tabName='fulltext', plate='', stock=case['symbol'][2:] + ',' + case['org_id'],
                               searchkey='实施', secid='', category='', trade='',
                               seDate=case['query_start'] + '~' + case['query_end'],
                               sortName='time', sortType='asc', isHLtitle='true')
                path = collector.request('query_' + case['symbol'] + '_' + str(page), 'POST',
                                         spec['announcement_endpoint'], payload)
                current_total, current = validate_page(json.loads(path.read_bytes()), case, page,
                                                       spec['page_size'], {r['announcement_id'] for r in rows})
                if total is not None and current_total != total:
                    raise ValueError('Changed pagination total')
                total = current_total
                rows.extend(current)
                if page * spec['page_size'] >= total:
                    break
            if len(rows) != total:
                raise ValueError('Incomplete directory')
            item.update(complete=True, announcements=rows, total=total)
            for row in rows:
                if not implementation_notice(row):
                    continue
                document = dict(row, downloaded=False)
                try:
                    if len(documents) >= spec['maximum_pdf_documents']:
                        raise ValueError('New investigation PDF budget exhausted')
                    path = collector.request('pdf_' + row['announcement_id'], 'GET', row['url'])
                    if not path.read_bytes().startswith(b'%PDF'):
                        raise ValueError('Non-PDF primary document response')
                    reader = PdfReader(path)
                    text_path = data / (row['announcement_id'] + '.txt')
                    with text_path.open('x') as stream:
                        stream.write('\n'.join('PAGE ' + str(i + 1) + '\n' + (p.extract_text() or '')
                                               for i, p in enumerate(reader.pages)))
                    document.update(downloaded=True, file=str(path.relative_to(ROOT)), sha256=sha(path),
                                    text_file=str(text_path.relative_to(ROOT)), text_sha256=sha(text_path),
                                    pages=len(reader.pages), visual_reviewed=False, issuer_terms_verified=False)
                except (ValueError, KeyError) as error:
                    document['error'] = str(error)
                documents.append(document)
        except (ValueError, KeyError) as error:
            item['error'] = str(error)
        cases.append(item)
        save(data / (case['symbol'] + '_discovery.json'), item)
    result = dict(phase='v84-primary-notice-discovery-not-model-optimization',
                  observed_at=datetime.now(timezone.utc).isoformat(), registration_commit=commit,
                  spec_sha256=sha(SPEC), cases=cases, documents=documents, requests=collector.calls,
                  actual_http_requests=len(collector.calls), issuer_terms_verified=False,
                  account_settlement_ready=False, model_changed=False, qualified_win_rate=None)
    save(report / 'summary.json', result)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'worker':
        worker(Path(sys.argv[2]))
    else:
        run()
