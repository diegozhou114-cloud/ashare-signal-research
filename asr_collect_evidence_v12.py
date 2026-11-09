"""Bounded serial free-source collection into v12; frozen evidence is read-only."""
import argparse
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import re
import time
import uuid

import pandas as pd
import requests

from asr_reference_ingest import ROOT, dump, sha

SPEC = ROOT/'research/asr_v12_evidence.json'
DATA = ROOT/'data_research/asr_v12'
PUB = ROOT/'reports_v3/asr_v12'


def checked_spec():
    spec = json.loads(SPEC.read_text())
    for relative, digest in spec['inputs_sha256'].items():
        if sha(ROOT/relative) != digest:
            raise ValueError('Changed preregistered input: '+relative)
    return spec


def request_receipt(name, method, url, **kwargs):
    """Cache successful byte receipts; persist every failed HTTP attempt as well."""
    spec = json.loads(SPEC.read_text())['collection']
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', name):
        raise ValueError('Invalid receipt name')
    directory = DATA/'http'
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory/'manifest.json'
    rows = json.loads(manifest.read_text()) if manifest.exists() else []
    query = {k: v for k, v in kwargs.items() if k in ['params', 'data']}
    for row in rows:
        if (row['method'], row['url'], row['query'], row.get('ok')) == (method, url, query, True):
            p = directory/row['file']
            if sha(p) != row['sha256']:
                raise ValueError('Changed receipt')
            return p, row
    for attempt in range(spec['attempts']):
        if len(rows) >= spec['maximum_requests']:
            raise ValueError('Preregistered request budget exhausted')
        row = dict(name=name, method=method, url=url, query=query, ok=False,
                   observed_at=datetime.now(timezone.utc).isoformat())
        try:
            response = requests.request(method, url, timeout=(5, spec['timeout_seconds']), **kwargs)
            suffix = '.pdf' if response.content.startswith(b'%PDF') else '.bin'
            p = directory/(name+'__'+uuid.uuid4().hex[:12]+suffix)
            p.write_bytes(response.content)
            row.update(status=response.status_code, response_url=response.url,
                       file=p.name, sha256=sha(p), ok=response.status_code == 200)
        except requests.RequestException as exc:
            row['error'] = str(exc)[:600]
        rows.append(row)
        dump(manifest, rows)
        if row['ok']:
            return p, row
        time.sleep(.3)
    raise ValueError('HTTP failed: '+str(row))


def actions():
    from akshare.datasets import get_ths_js
    from py_mini_racer import MiniRacer
    spec = checked_spec()
    js = MiniRacer()
    js.eval(Path(get_ths_js('cninfo.js')).read_text())
    result = []
    for symbol in spec['action_symbols']:
        item = dict(symbol=symbol, ok=False, primary_verified=False)
        try:
            path, receipt = request_receipt('actions_'+symbol, 'POST', spec['collection']['action_endpoint'],
                params={'scode': symbol[2:]}, headers={'Accept-Enckey': js.call('getResCode1'),
                'Referer': 'http://webapi.cninfo.com.cn/', 'User-Agent': 'Mozilla/5.0'})
            rows = json.loads(path.read_text())['records']
            if not isinstance(rows, list):
                raise ValueError('Invalid records')
            # This endpoint normally omits the security code in each row. Identity
            # is then the recorded scode query, pending issuer-PDF verification.
            if any('SECCODE' in r and str(r['SECCODE']) != symbol[2:] for r in rows):
                raise ValueError('Wrong issuer action record')
            item.update(ok=True, source_rows=rows, rows=len(rows), receipt_sha256=receipt['sha256'],
                        receipt_file=str(path.relative_to(ROOT)), empty_is_not_no_actions=not rows)
        except (ValueError, KeyError) as exc:
            item['error'] = str(exc)
        result.append(item)
        dump(DATA/'action_candidates.json', result)
        print('ACTIONS', len(result), '/', len(spec['action_symbols']), symbol, item['ok'], flush=True)
    return result


def query_announcements(symbol, keyword, start, end):
    mapping, _ = request_receipt('stock_map', 'GET', 'https://www.cninfo.com.cn/new/data/szse_stock.json')
    ids = {v['code']: v['orgId'] for v in json.loads(mapping.read_text())['stockList']}
    token = hashlib.sha256((symbol+keyword+start+end).encode()).hexdigest()[:16]
    result = []
    for page in range(1, 21):
        payload = dict(pageNum=str(page), pageSize='30', column='szse', tabName='fulltext', plate='',
            stock=symbol[2:]+','+ids[symbol[2:]], searchkey=keyword, secid='', category='', trade='',
            seDate=start+'~'+end, sortName='time', sortType='asc', isHLtitle='true')
        path, receipt = request_receipt('query_'+token+'_'+str(page), 'POST',
            'https://www.cninfo.com.cn/new/hisAnnouncement/query', data=payload)
        value = json.loads(path.read_text())
        total = int(value['totalAnnouncement'])
        for row in value.get('announcements') or []:
            if str(row['secCode']) != symbol[2:]:
                raise ValueError('Wrong issuer announcement')
            date = pd.Timestamp(row['announcementTime'], unit='ms', tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d')
            if not start <= date <= end:
                raise ValueError('Announcement outside query clock')
            result.append(dict(symbol=symbol, title=html.unescape(re.sub('<[^>]+>', '', row['announcementTitle'])),
                published_date=date, url='https://static.cninfo.com.cn/'+row['adjunctUrl'].lstrip('/'),
                announcement_id=str(row['announcementId']), query_receipt_sha256=receipt['sha256'], primary_reviewed=False))
        if page*30 >= total:
            break
    if len(result) != total or len({r['announcement_id'] for r in result}) != len(result):
        raise ValueError('Incomplete or duplicate announcement pages')
    return result


def discover():
    spec = checked_spec()
    old = json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())
    cases = {x['symbol']: x for x in old['exit_cases']}
    result = []
    for symbol in spec['overdue_symbols']:
        start = cases[symbol]['delisted_date']
        for word in ['股份转让', '确权', '挂牌', '股份登记']:
            item = dict(symbol=symbol, keyword=word, start=start, end=spec['evidence_cutoff'], ok=False)
            try:
                item.update(rows=query_announcements(symbol, word, start, spec['evidence_cutoff']), ok=True)
            except (ValueError, KeyError) as exc:
                item['error'] = str(exc)
            result.append(item)
            dump(DATA/'exit_discovery.json', result)
            print('EXIT', symbol, word, item['ok'], len(item.get('rows', [])), flush=True)
    return result


def neeQ_announcements(code, start, end):
    """Public delisted-board query discovered in NEEQ's disclosure.min.js.

    flag=1 is the site's historical search; flag=0 can return an empty default
    view. Complete every reported page before treating the result as a search.
    """
    rows, total = [], None
    for page in range(20):
        payload = dict(flag='1', page=str(page), companyCd=code, isNewThree='0',
            startTime=start, endTime=end, keyword='', **{'needFields[]':
            ['companyCd', 'companyName', 'disclosureTitle', 'disclosurePostTitle',
             'destFilePath', 'publishDate', 'fileExt']})
        path, receipt = request_receipt('neeq_'+code+'_'+str(page), 'POST',
            'http://www.neeq.com.cn/disclosureInfoController/infoResult_en.do',
            params={'callback': 'asr'}, data=payload, headers={'User-Agent': 'Mozilla/5.0',
            'Referer': 'http://www.neeq.com.cn/disclosure/snadc_announcement.html'})
        text = path.read_text().strip()
        if not text.startswith('asr(') or not text.endswith(')'):
            raise ValueError('Invalid public JSONP response')
        value = json.loads(text[4:-1])[0]['listInfo']
        if (value['number'] != page or value['size'] != 20 or
                value['numberOfElements'] != len(value['content']) or
                (total is not None and total != value['totalElements'])):
            raise ValueError('Changed or misnumbered NEEQ page')
        total = value['totalElements']
        for raw in value['content']:
            if raw['companyCd'] != code or not start <= raw['publishDate'] <= end:
                raise ValueError('Wrong NEEQ issuer or publication clock')
            rows.append(dict(raw, receipt_sha256=receipt['sha256']))
        if value['lastPage']:
            break
    if len(rows) != value['totalElements'] or len({r['destFilePath'] for r in rows}) != len(rows):
        raise ValueError('Incomplete/duplicate NEEQ search')
    return sorted(rows, key=lambda r: (r['publishDate'], r['destFilePath']))


def discover_neeq():
    checked_spec()
    mapping = dict(sh600297=('400245', '2024-08-28'), sh600321=('400217', '2024-06-27'),
        sh600466=('400165', '2023-06-06'), sz000861=('400251', '2024-09-18'),
        sz000982=('400236', '2024-08-12'))
    # Mapping is a current-source search lead, NOT proof of historical identity.
    # PDFs must establish the full legal entity and old/new codes separately.
    rows = []
    for symbol, (code, start) in mapping.items():
        end = str((pd.Timestamp(start)+pd.Timedelta(days=364)).date())
        item = dict(symbol=symbol, code=code, start=start, end=end, ok=False)
        try:
            item.update(rows=neeQ_announcements(code, start, end), ok=True)
        except (ValueError, KeyError) as exc:
            item['error'] = str(exc)
        rows.append(item)
        dump(DATA/'neeq_complete_discovery.json', rows)
        print('NEEQ', symbol, item['ok'], len(item.get('rows', [])), flush=True)
    return rows


def document(name, url, **request_kwargs):
    from pypdf import PdfReader
    path, receipt = request_receipt(name, 'GET', url, **request_kwargs)
    if not path.read_bytes().startswith(b'%PDF'):
        raise ValueError('Not a PDF')
    pdfs = [p for p in (DATA/'http').glob('*.pdf')]
    if len(pdfs) > json.loads(SPEC.read_text())['collection']['max_documents']:
        raise ValueError('Document budget exceeded')
    reader = PdfReader(path)
    text = path.with_suffix('.txt')
    text.write_text('\n'.join('PAGE '+str(i+1)+'\n'+(p.extract_text() or '') for i, p in enumerate(reader.pages)))
    return dict(url=url, file=str(path.relative_to(ROOT)), sha256=receipt['sha256'],
                text_file=str(text.relative_to(ROOT)), text_sha256=sha(text), pages=len(reader.pages))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('phase', choices=['actions', 'discover', 'neeq', 'document'])
    p.add_argument('--url')
    p.add_argument('--name')
    args = p.parse_args()
    if args.phase == 'document':
        print(json.dumps(document(args.name, args.url)))
    else:
        {'actions': actions, 'discover': discover, 'neeq': discover_neeq}[args.phase]()
