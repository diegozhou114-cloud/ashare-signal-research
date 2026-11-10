"""Bounded serial primary discovery; frozen sources remain read-only."""
from datetime import datetime, timezone
import html
import json
import re
import uuid

import pandas as pd
import requests

from asr_reference_ingest import ROOT, dump, sha

SPEC = ROOT/'research/asr_v15_legacy_distribution.json'
DATA = ROOT/'data_research/asr_v15'
PUB = ROOT/'reports_v3/asr_v15'


def request(name,method,url,**kwargs):
    directory = DATA/'http';directory.mkdir(parents=True,exist_ok=True)
    manifest = directory/'manifest.json'
    rows = json.loads(manifest.read_text()) if manifest.exists() else []
    budget = json.loads(SPEC.read_text())['collection']
    query = {k:v for k,v in kwargs.items() if k in ['params','data']}
    for r in rows:
        if (r['method'],r['url'],r['query'],r['ok']) == (method,url,query,True):
            path = directory/r['file']
            if sha(path) != r['sha256']: raise ValueError('Changed cached receipt')
            return path,r
    for _ in range(budget['attempts']):
        if len(rows) >= budget['maximum_requests']: raise ValueError('Request budget exhausted')
        row = dict(name=name,method=method,url=url,query=query,ok=False,observed_at=datetime.now(timezone.utc).isoformat())
        try:
            response = requests.request(method,url,timeout=(5,budget['timeout_seconds']),**kwargs)
            path = directory/(name+'__'+uuid.uuid4().hex[:12]+('.pdf' if response.content.startswith(b'%PDF') else '.bin'))
            path.write_bytes(response.content)
            row.update(status=response.status_code,file=path.name,sha256=sha(path),response_url=response.url,ok=response.status_code == 200)
        except requests.RequestException as exc: row['error'] = str(exc)[:500]
        rows.append(row);dump(manifest,rows)
        if len(list(directory.glob('*.pdf'))) > budget['max_documents']: raise ValueError('PDF budget exhausted')
        if row['ok']: return path,row
    raise ValueError('HTTP failed: '+str(row))


def rights_discovery():
    review = json.loads((ROOT/'research/asr_v13_reviewed_actions.json').read_text())
    path,_ = request('stock_map','GET','https://www.cninfo.com.cn/new/data/szse_stock.json')
    ids = {r['code']:r['orgId'] for r in json.loads(path.read_text())['stockList']}
    output = []
    for e in review['rights_contracts']:
        symbol = e['symbol'];start = e['sources'][0]['published_date']
        end = str((pd.Timestamp(e['ex_date'])+pd.Timedelta(days=120)).date());rows = [];receipts = []
        try:
            for page in range(1,21):
                data = dict(pageNum=str(page),pageSize='30',column='szse',tabName='fulltext',plate='',
                    stock=symbol[2:]+','+ids[symbol[2:]],searchkey='上市',secid='',category='',trade='',
                    seDate=start+'~'+end,sortName='time',sortType='asc',isHLtitle='true')
                path,receipt = request('listing_query_'+symbol+'_'+str(page),'POST',
                    'https://www.cninfo.com.cn/new/hisAnnouncement/query',data=data)
                value = json.loads(path.read_text());receipts.append(dict(file=str(path.relative_to(ROOT)),sha256=receipt['sha256']))
                for r in value.get('announcements') or []:
                    date = pd.Timestamp(r['announcementTime'],unit='ms',tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d')
                    if r['secCode'] != symbol[2:] or not start <= date <= end: raise ValueError('Wrong query identity/date')
                    rows.append(dict(symbol=symbol,announcement_id=str(r['announcementId']),published_date=date,
                        title=html.unescape(re.sub('<[^>]+>','',r['announcementTitle'])),
                        url='https://static.cninfo.com.cn/'+r['adjunctUrl'].lstrip('/')))
                if page*30 >= value['totalAnnouncement']: break
            if len(rows) != value['totalAnnouncement'] or len({r['announcement_id'] for r in rows}) != len(rows):
                raise ValueError('Incomplete/duplicate query')
            item = dict(symbol=symbol,start=start,end=end,keyword='上市',rows=rows,receipts=receipts,complete=True)
            docs = []
            for r in rows:
                if '配股' in r['title'] and '上市' in r['title']:
                    p,receipt = request('listing_'+r['announcement_id'],'GET',r['url'])
                    docs.append(dict(r,file=str(p.relative_to(ROOT)),sha256=receipt['sha256'],is_pdf=p.read_bytes().startswith(b'%PDF')))
            item['documents'] = docs
        except (ValueError,KeyError) as exc: item = dict(symbol=symbol,start=start,end=end,complete=False,error=str(exc),rows=rows,receipts=receipts)
        output.append(item);dump(DATA/'rights_discovery.json',output)
        print(symbol,item['complete'],len(rows),flush=True)
    return output


if __name__ == '__main__': rights_discovery()
