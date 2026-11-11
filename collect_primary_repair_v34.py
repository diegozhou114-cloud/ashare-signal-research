"""Collect only the registered issuer windows, retaining every response and failure."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urljoin, urlparse
import uuid
from zoneinfo import ZoneInfo

from pypdf import PdfReader
import requests

ROOT = Path(__file__).resolve().parent
PUB = ROOT/'reports_v3/asr_v34'
DATA = ROOT/'data_research/asr_v34'
SPEC = 'research/asr_v34_primary_repair.json'
REGISTRATION = 'dddd884'
AMENDMENT = 'research/asr_v34_pagination_amendment.json'
AMENDMENT_COMMIT = '0f1b837'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path,obj):
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n');temp.replace(path)


def checked_spec():
    raw=(ROOT/SPEC).read_bytes()
    if raw!=subprocess.check_output(['git','show',REGISTRATION+':'+SPEC],cwd=ROOT):raise ValueError('Registration changed')
    spec=json.loads(raw)
    for p,h in spec['input_sha256'].items():
        if sha(ROOT/p)!=h:raise ValueError('Frozen input changed: '+p)
    amendment_raw=(ROOT/AMENDMENT).read_bytes()
    assert amendment_raw==subprocess.check_output(['git','show',AMENDMENT_COMMIT+':'+AMENDMENT],cwd=ROOT)
    amendment=json.loads(amendment_raw)
    for p,h in amendment['initial_files_sha256'].items():assert sha(ROOT/p)==h
    spec['collection'].update(amendment['collection_overrides'])
    return spec


class Collector:
    def __init__(self,spec):
        self.spec=spec;self.budget=spec['collection']
        PUB.mkdir(exist_ok=True);(DATA/'http').mkdir(parents=True,exist_ok=True)
        self.path=PUB/'requests.json';self.records=json.loads(self.path.read_text()) if self.path.exists() else []
        self.session=requests.Session()
        self.session.headers.update({'User-Agent':'Mozilla/5.0 (public financial research)','Referer':'https://www.cninfo.com.cn/'})

    def request(self,name,method,url,data=None):
        for hop in range(5):
            if urlparse(url).scheme!='https' or urlparse(url).hostname not in self.budget['approved_source_hosts']:
                raise ValueError('Unregistered source host or scheme')
            key=[method,url,data]
            previous=[r for r in self.records if r['key']==key]
            good=next((r for r in previous if r.get('status_code')==200),None)
            if good:
                path=ROOT/good['file'];assert sha(path)==good['sha256'];return path
            response=None
            while len(previous)<self.budget['attempts_per_unique_request']:
                if len(self.records)>=self.budget['maximum_requests']:raise ValueError('HTTP budget exhausted')
                if url.lower().endswith('.pdf') and sum(r.get('is_pdf',False) for r in self.records)>=self.budget['maximum_pdf_documents']:
                    raise ValueError('New PDF budget exhausted')
                row=dict(name=name,key=key,requested_at=datetime.now(timezone.utc).isoformat(),attempt=len(previous)+1,state='STARTED')
                self.records.append(row);save(self.path,self.records)
                try:
                    response=self.session.request(method,url,data=data,timeout=(5,self.budget['timeout_seconds']),allow_redirects=False)
                    payload=response.content;is_pdf=payload.startswith(b'%PDF')
                    path=DATA/'http'/(name+'__'+uuid.uuid4().hex[:12]+('.pdf' if is_pdf else '.bin'))
                    with path.open('xb') as f:f.write(payload)
                    row.update(state='RESPONSE',status_code=response.status_code,file=str(path.relative_to(ROOT)),
                               sha256=sha(path),bytes=len(payload),is_pdf=is_pdf,content_type=response.headers.get('Content-Type'),
                               location=response.headers.get('Location'))
                except requests.RequestException as exc:
                    row.update(state='ERROR',error=str(exc));response=None
                save(self.path,self.records);previous.append(row)
                print('HTTP',len(self.records),name,row['state'],row.get('status_code'),flush=True)
                if response is not None and response.status_code in [200,301,302,303,307,308]:break
            if response is None:raise ValueError('HTTP attempts exhausted: '+name)
            if response.status_code==200:return path
            if response.status_code not in [301,302,303,307,308]:raise ValueError('Non-success HTTP: '+str(response.status_code))
            url=urljoin(url,response.headers['Location'])
            if response.status_code in [301,302,303]:method='GET';data=None
        raise ValueError('Redirect limit')

    def directory(self,event,org_id):
        found=[];total=None;receipts=[]
        seen_ids=set()
        for page in range(1,self.budget['max_pages_per_issuer']+1):
            payload=dict(pageNum=str(page),pageSize=str(self.budget['page_size']),column='szse',tabName='fulltext',plate='',
                stock=event['symbol'][2:]+','+org_id,searchkey='',secid='',category='',trade='',
                seDate=event['query_start']+'~'+event['query_end'],sortName='time',sortType='asc',isHLtitle='true')
            token=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
            url=self.budget['announcement_endpoint']+'?asr_v34_page='+token
            path=self.request('query_'+str(event['index'])+'_'+str(page),'POST',url,payload)
            body=json.loads(path.read_bytes());rows=body.get('announcements') or [];reported=body['totalAnnouncement']
            assert type(reported) is int and reported>=0 and (total is None or total==reported)
            assert len(rows)<=self.budget['page_size'];total=reported
            expected=min(self.budget['page_size'],max(0,total-(page-1)*self.budget['page_size']))
            assert len(rows)==expected,('Incomplete page',event['index'],page,len(rows),expected)
            ids={str(row['announcementId']) for row in rows}
            assert not rows or ids-seen_ids,('Repeated directory page',event['index'],page)
            seen_ids.update(ids)
            receipts.append(dict(file=str(path.relative_to(ROOT)),sha256=sha(path),page=page,total=total))
            found.extend(rows)
            if page*self.budget['page_size']>=total:break
        assert len(found)==total,('Incomplete directory',event['index'],len(found),total)
        unique={};duplicates=[]
        for position,row in enumerate(found):
            ident=str(row['announcementId'])
            if ident in unique:
                assert unique[ident]['raw']==row,('Conflicting duplicate',ident)
                duplicates.append(dict(announcement_id=ident,raw_position=position));continue
            day=datetime.fromtimestamp(row['announcementTime']/1000,timezone.utc).astimezone(ZoneInfo('Asia/Shanghai')).date().isoformat()
            assert row['secCode']==event['symbol'][2:] and event['query_start']<=day<=event['query_end']
            adjunct=row['adjunctUrl'].lstrip('/');assert adjunct.startswith('finalpage/')
            unique[ident]=dict(symbol=event['symbol'],announcement_id=ident,published_date=day,
                title=html.unescape(re.sub('<[^>]+>','',row['announcementTitle'])),url='https://static.cninfo.com.cn/'+adjunct,raw=row)
        return dict(index=event['index'],symbol=event['symbol'],query_start=event['query_start'],query_end=event['query_end'],
                    total_raw_rows=total,announcements=list(unique.values()),exact_duplicate_rows=duplicates,receipts=receipts,complete=True)


def collect():
    spec=checked_spec();collector=Collector(spec)
    map_rows=json.loads((ROOT/spec['collection']['stock_map_file']).read_bytes())['stockList']
    orgs={r['code']:r['orgId'] for r in map_rows}
    directories=[];selected={}
    for event in spec['events']:
        if not event['new_issuer_discovery']:continue
        try:
            directory=collector.directory(event,orgs[event['symbol'][2:]])
            for row in directory['announcements']:
                title=row['title']
                if any(s in title for s in collector.budget['issuer_subjects']) and any(a in title for a in collector.budget['issuer_actions']):
                    selected[row['announcement_id']]=dict(row,event_index=event['index'])
        except (ValueError,AssertionError,KeyError,TypeError) as exc:
            directory=dict(index=event['index'],symbol=event['symbol'],complete=False,error=str(exc))
        directories.append(directory);save(PUB/'directories.json',directories)
        print('DIRECTORY',event['index'],directory['complete'],len(selected),'selected cumulative',flush=True)
    cached={d['announcement_id']:d for d in json.loads((ROOT/'reports_v3/asr_v24/documents_revised.json').read_text()) if d.get('download_ok')}
    docs=[]
    for row in sorted(selected.values(),key=lambda r:(r['published_date'],r['announcement_id'])):
        result=dict(row,source_reviewed=False)
        try:
            old=cached.get(row['announcement_id'])
            if old:
                path=ROOT/old['file'];assert old['url']==row['url'] and sha(path)==old['sha256']
                result['reused_frozen_pdf']=True
            else:
                path=collector.request('pdf_'+row['announcement_id'],'GET',row['url']);result['reused_frozen_pdf']=False
            if not path.read_bytes().startswith(b'%PDF'):raise ValueError('Non-PDF source retained; not executed')
            texts=[p.extract_text() or '' for p in PdfReader(path).pages];assert texts
            result.update(source_file=str(path.relative_to(ROOT)),source_sha256=sha(path),pages=[dict(page=i+1,text=t) for i,t in enumerate(texts)],source_available=True)
        except (ValueError,AssertionError,KeyError,TypeError) as exc:
            result.update(source_available=False,error=str(exc))
        docs.append(result);save(PUB/'documents.json',docs)
        print('DOCUMENT',row['announcement_id'],result['source_available'],result.get('reused_frozen_pdf'),flush=True)
    summary=dict(phase=spec['phase'],registration_commit=REGISTRATION,pagination_amendment_commit=AMENDMENT_COMMIT,issuer_directories=len(directories),
        complete_issuer_directories=sum(d['complete'] for d in directories),selected_document_records=len(docs),
        available_documents=sum(d['source_available'] for d in docs),network_requests=len(collector.records),
        status_counts=dict(Counter(str(r.get('status_code',r['state'])) for r in collector.records)),
        all_available_source_documents_reviewed=False,new_issuer_terms_certifications=0,new_market_backtest=False,qualified_win_rate=None)
    save(PUB/'collection_summary.json',summary);print(json.dumps(summary,ensure_ascii=False),flush=True)


if __name__=='__main__':
    collect()
