"""Bounded serial retrieval of issuer suspension and valuation-rule evidence."""
from datetime import datetime, timezone
import hashlib
import html
import json
import re
import subprocess
import uuid

import pandas as pd
import requests
from pypdf import PdfReader

from asr_reference_ingest import ROOT, dump, sha

SPEC = ROOT/'research/asr_v22_suspension_marks.json'
DATA = ROOT/'data_research/asr_v22'
PUB = ROOT/'reports_v3/asr_v22'


def checked_spec():
    assert SPEC.read_bytes() == subprocess.check_output(['git','show','755368a:research/asr_v22_suspension_marks.json'],cwd=ROOT)
    spec = json.loads(SPEC.read_text())
    for p,h in spec['frozen_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed frozen input: '+p)
    return spec


def request(name,method,url,**kwargs):
    budget = json.loads(SPEC.read_text())['collection'];directory = DATA/'http';directory.mkdir(parents=True,exist_ok=True);PUB.mkdir(exist_ok=True)
    manifest = PUB/'http_manifest.json';rows = json.loads(manifest.read_text()) if manifest.exists() else []
    for attempt in range(budget['attempts']):
        if len(rows) >= budget['maximum_requests']: raise ValueError('Request budget exhausted')
        row = dict(name=name,method=method,url=url,query={k:v for k,v in kwargs.items() if k in ['params','data']},
            requested_at=datetime.now(timezone.utc).isoformat(),ok=False,attempt=attempt+1)
        path = None
        try:
            response = requests.request(method,url,timeout=(5,budget['timeout_seconds']),**kwargs)
            path = directory/(name+'__'+uuid.uuid4().hex[:12]+('.pdf' if response.content.startswith(b'%PDF') else '.bin'))
            path.write_bytes(response.content);row.update(status_code=response.status_code,final_url=response.url,
                file=str(path.relative_to(ROOT)),sha256=sha(path),bytes=len(response.content),ok=response.status_code == 200)
        except requests.RequestException as exc: row['error'] = str(exc)[:500]
        rows.append(row);dump(manifest,rows)
        if row['ok']: return path,row
    raise ValueError('HTTP failed: '+str(row))


def announcements(symbol,start,end,keyword):
    stock_map = json.loads((ROOT/'data_research/asr_v12/http/stock_map__4fe433f8f52b.bin').read_text())
    org = next(r['orgId'] for r in stock_map['stockList'] if r['code'] == symbol[2:])
    rows = [];token = hashlib.sha256(keyword.encode()).hexdigest()[:6]
    for page in range(1,21):
        payload = dict(pageNum=str(page),pageSize='30',column='szse' if symbol.startswith('sz') else 'sse',tabName='fulltext',plate='',
            stock=symbol[2:]+','+org,searchkey=keyword,secid='',category='',trade='',seDate=start+'~'+end,sortName='time',sortType='asc',isHLtitle='true')
        path,receipt = request('query_'+symbol+'_'+token+'_'+str(page),'POST','https://www.cninfo.com.cn/new/hisAnnouncement/query',data=payload)
        value = json.loads(path.read_text())
        for r in value.get('announcements') or []:
            day = pd.Timestamp(r['announcementTime'],unit='ms',tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d')
            if r['secCode'] != symbol[2:] or not start <= day <= end: raise ValueError('Wrong query issuer/date')
            rows.append(dict(symbol=symbol,announcement_id=str(r['announcementId']),published_date=day,
                title=html.unescape(re.sub('<[^>]+>','',r['announcementTitle'])),url='https://static.cninfo.com.cn/'+r['adjunctUrl'].lstrip('/'),
                query_receipt_file=str(path.relative_to(ROOT)),query_receipt_sha256=receipt['sha256']))
        if page*30 >= value['totalAnnouncement']: break
    if len(rows) != value['totalAnnouncement'] or len({r['announcement_id'] for r in rows}) != len(rows):
        raise ValueError('Incomplete/duplicate pagination')
    return rows


def document(row):
    if len(list((DATA/'http').glob('*.pdf'))) >= json.loads(SPEC.read_text())['collection']['max_documents']:
        raise ValueError('Document budget exhausted')
    path,receipt = request('pdf_'+row['announcement_id'],'GET',row['url'])
    if not path.read_bytes().startswith(b'%PDF'): raise ValueError('Not a PDF')
    reader = PdfReader(path);text = DATA/'text'/(receipt['sha256']+'.txt');text.parent.mkdir(exist_ok=True)
    text.write_text('\n'.join('PAGE '+str(i+1)+'\n'+(p.extract_text() or '') for i,p in enumerate(reader.pages)))
    return dict(row,file=str(path.relative_to(ROOT)),sha256=receipt['sha256'],text_file=str(text.relative_to(ROOT)),text_sha256=sha(text),pages=len(reader.pages))


def discover():
    spec = checked_spec();rows = []
    for symbol in sorted(spec['missing_holding_dates']):
        targets = [t for t in spec['targets'] if t['symbol'] == symbol]
        start = str((pd.Timestamp(min(t['entry_date'] for t in targets))-pd.Timedelta(days=7)).date())
        end = str((pd.Timestamp(max(t['exit_date'] for t in targets))+pd.Timedelta(days=7)).date())
        for keyword in ['停牌','复牌']:
            result = dict(symbol=symbol,start=start,end=end,keyword=keyword)
            try: result.update(rows=announcements(symbol,start,end,keyword),ok=True)
            except (ValueError,KeyError) as exc: result.update(ok=False,error=str(exc))
            rows.append(result);dump(DATA/'discovery.json',rows);print(symbol,keyword,result['ok'],len(result.get('rows',[])),flush=True)
    return rows


if __name__ == '__main__': discover()
