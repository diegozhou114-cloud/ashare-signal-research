"""Bounded serial primary-action discovery; reuse frozen v12 bytes read-only."""
from datetime import datetime, timezone
import hashlib
import html
import json
import re
import uuid

import pandas as pd
import requests
from pypdf import PdfReader

from asr_reference_ingest import ROOT, dump, sha

SPEC = ROOT/'research/asr_v13_action_identity.json'
DATA = ROOT/'data_research/asr_v13'
PUB = ROOT/'reports_v3/asr_v13'


def checked_spec():
    spec = json.loads(SPEC.read_text())
    for name, digest in spec['inputs_sha256'].items():
        if sha(ROOT/name) != digest:
            raise ValueError('Changed registered input: '+name)
    return spec


def request(name, method, url, **kwargs):
    directory = DATA/'http'
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory/'manifest.json'
    rows = json.loads(manifest.read_text()) if manifest.exists() else []
    query = {k: v for k, v in kwargs.items() if k in ['params', 'data']}
    for base, receipts in [(directory, rows), (ROOT/'data_research/asr_v12/http',
            json.loads((ROOT/'data_research/asr_v12/http/manifest.json').read_text()))]:
        for row in receipts:
            if (row['method'], row['url'], row['query'], row['ok']) == (method, url, query, True):
                path = base/row['file']
                if sha(path) != row['sha256']:
                    raise ValueError('Changed source receipt')
                return path, row
    spec = json.loads(SPEC.read_text())['collection']
    for _ in range(spec['attempts']):
        if len(rows) >= spec['maximum_requests']:
            raise ValueError('Request budget exhausted')
        row = dict(name=name, method=method, url=url, query=query, ok=False,
                   observed_at=datetime.now(timezone.utc).isoformat())
        try:
            response = requests.request(method, url, timeout=(5, spec['timeout_seconds']), **kwargs)
            path = directory/(name+'__'+uuid.uuid4().hex[:12]+('.pdf' if response.content.startswith(b'%PDF') else '.bin'))
            path.write_bytes(response.content)
            row.update(status=response.status_code, file=path.name, sha256=sha(path),
                       response_url=response.url, ok=response.status_code == 200)
        except requests.RequestException as exc:
            row['error'] = str(exc)[:500]
        rows.append(row)
        dump(manifest, rows)
        if row['ok']:
            return path, row
    raise ValueError('HTTP failed: '+str(row))


def announcements(symbol, start, end, keyword='实施'):
    path, _ = request('stock_map', 'GET', 'https://www.cninfo.com.cn/new/data/szse_stock.json')
    ids = {r['code']: r['orgId'] for r in json.loads(path.read_text())['stockList']}
    rows = []
    for page in range(1, 21):
        payload = dict(pageNum=str(page), pageSize='30', column='szse', tabName='fulltext', plate='',
            stock=symbol[2:]+','+ids[symbol[2:]], searchkey=keyword, secid='', category='', trade='',
            seDate=start+'~'+end, sortName='time', sortType='asc', isHLtitle='true')
        token = hashlib.sha256(keyword.encode()).hexdigest()[:6]
        path, receipt = request('query_'+symbol+'_'+token+'_'+str(page), 'POST',
            'https://www.cninfo.com.cn/new/hisAnnouncement/query', data=payload)
        value = json.loads(path.read_text())
        for r in value.get('announcements') or []:
            date = pd.Timestamp(r['announcementTime'], unit='ms', tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d')
            if r['secCode'] != symbol[2:] or not start <= date <= end:
                raise ValueError('Wrong query issuer/date')
            rows.append(dict(symbol=symbol, announcement_id=str(r['announcementId']), published_date=date,
                title=html.unescape(re.sub('<[^>]+>', '', r['announcementTitle'])),
                url='https://static.cninfo.com.cn/'+r['adjunctUrl'].lstrip('/'),
                query_receipt_file=str(path.relative_to(ROOT)), query_receipt_sha256=receipt['sha256']))
        if page*30 >= value['totalAnnouncement']:
            break
    if len(rows) != value['totalAnnouncement'] or len({r['announcement_id'] for r in rows}) != len(rows):
        raise ValueError('Incomplete/duplicate announcement pagination')
    return rows


def document(row):
    path, receipt = request('pdf_'+row['announcement_id'], 'GET', row['url'])
    if not path.read_bytes().startswith(b'%PDF'):
        raise ValueError('Not a PDF')
    if len(list((DATA/'http').glob('*.pdf'))) > json.loads(SPEC.read_text())['collection']['max_documents']:
        raise ValueError('PDF budget exceeded')
    reader = PdfReader(path)
    text = DATA/'text'/(receipt['sha256']+'.txt')
    text.parent.mkdir(exist_ok=True)
    text.write_text('\n'.join('PAGE '+str(i+1)+'\n'+(p.extract_text() or '') for i, p in enumerate(reader.pages)))
    return dict(row, file=str(path.relative_to(ROOT)), sha256=receipt['sha256'],
        text_file=str(text.relative_to(ROOT)), text_sha256=sha(text), pages=len(reader.pages), download_ok=True)


def collect():
    spec = checked_spec()
    searches, documents, seen = [], [], set()
    # All prior25 date-reviewed PDFs are term-review targets, regardless of PnL.
    review = json.loads((ROOT/'research/asr_v12_reviewed_record_dates.json').read_text())['events']
    for e in review:
        row = dict(symbol=e['symbol'], announcement_id=e['announcement_id'], published_date=e['announcement_date'],
                   url=e['url'], title=e['title'])
        documents.append(document(row));seen.add(e['announcement_id'])
    for e in spec['missing_events']:
        end = e['original_factor_event_date']
        start = str((pd.Timestamp(end)-pd.Timedelta(days=spec['collection']['discovery_lookback_calendar_days'])).date())
        item = dict(e, start=start, end=end, ok=False)
        try:
            item.update(rows=announcements(e['symbol'], start, end), ok=True)
        except (ValueError, KeyError) as exc:
            item['error'] = str(exc)
        searches.append(item)
        dump(DATA/'discovery.json', searches)
        for row in item.get('rows', []):
            if row['announcement_id'] in seen or not any(w in row['title'] for w in ['分派', '分配', '转增', '配股']):
                continue
            seen.add(row['announcement_id'])
            try:
                documents.append(document(row))
            except (ValueError, KeyError) as exc:
                documents.append(dict(row, download_ok=False, error=str(exc)))
            dump(DATA/'documents.json', documents)
        print('DISCOVERY', e['symbol'], item['ok'], len(item.get('rows', [])), 'documents', len(documents), flush=True)
    dump(DATA/'documents.json', documents)
    return searches, collect_rights(documents)


def collect_rights(documents=None):
    """Same fixed19 issuer/date windows; retain issue/result and prospectus bytes."""
    spec = checked_spec()
    if documents is None:
        documents = json.loads((DATA/'documents.json').read_text())
    searches = []
    seen = {d['announcement_id'] for d in documents}
    for event in spec['missing_events']:
        end = event['original_factor_event_date']
        start = str((pd.Timestamp(end)-pd.Timedelta(days=spec['collection']['discovery_lookback_calendar_days'])).date())
        item = dict(event, start=start, end=end, keyword='配股', ok=False)
        try:
            item.update(rows=announcements(event['symbol'], start, end, '配股'), ok=True)
        except (ValueError, KeyError) as exc:
            item['error'] = str(exc)
        searches.append(item)
        dump(DATA/'rights_discovery.json', searches)
        for row in item.get('rows', []):
            if row['announcement_id'] in seen or not any(w in row['title'] for w in ['发行公告', '发行结果', '说明书摘要']):
                continue
            seen.add(row['announcement_id'])
            try:
                documents.append(document(row))
            except (ValueError, KeyError) as exc:
                documents.append(dict(row, download_ok=False, error=str(exc)))
            dump(DATA/'documents.json', documents)
    dump(DATA/'documents.json', documents)
    return documents


if __name__ == '__main__':
    collect()
