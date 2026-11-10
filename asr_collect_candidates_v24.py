"""Resumable, serial primary-announcement collection for all216 asr events."""
from collections import Counter
from datetime import datetime, timezone
import fcntl
import hashlib
import html
import json
import re
import subprocess
import uuid

import pandas as pd
from pypdf import PdfReader
from pypdf.errors import PdfReadError
import requests

from asr_reference_ingest import ROOT, dump, sha

SPEC = ROOT/'research/asr_v24_asr_candidate_batch.json'
DATA = ROOT/'data_research/asr_v24'
PUB = ROOT/'reports_v3/asr_v24'
REGISTRATION = 'c131e8d'
SESSION = requests.Session()


def checked_spec():
    original = subprocess.check_output(['git','show',REGISTRATION+':research/asr_v24_asr_candidate_batch.json'],cwd=ROOT)
    if original != SPEC.read_bytes(): raise ValueError('Changed v24 preregistration')
    spec = json.loads(original)
    for p,h in spec['frozen_sha256'].items():
        if sha(ROOT/p) != h: raise ValueError('Changed frozen input: '+p)
    return spec


def request_key(method,url,query):
    return json.dumps([method,url,query],ensure_ascii=False,sort_keys=True,separators=(',',':'))


class Collector:
    def __init__(self,spec):
        self.spec=spec;self.budget=spec['collection'];self.directory=DATA/'http'
        self.directory.mkdir(parents=True,exist_ok=True);PUB.mkdir(parents=True,exist_ok=True)
        self.manifest=PUB/'http_manifest.json'
        self.receipts=json.loads(self.manifest.read_text()) if self.manifest.exists() else []
        self.reused=json.loads((PUB/'cache_reuse.json').read_text()) if (PUB/'cache_reuse.json').exists() else []
        self.cache={};self.attempts=Counter()
        for manifest in sorted((ROOT/'data_research').glob('asr_v*/http/manifest.json')):
            m=re.fullmatch(r'asr_v(\d+)',manifest.parent.parent.name)
            if not m or int(m.group(1)) >= 24: continue
            for row in json.loads(manifest.read_text()):
                if row.get('ok') and all(k in row for k in ['method','url','query','file','sha256']):
                    path=ROOT/row['file'] if row['file'].startswith('data_research/') else manifest.parent/row['file']
                    self.cache[request_key(row['method'],row['url'],row['query'])]=(path,row['sha256'],str(manifest.relative_to(ROOT)))
        for row in self.receipts:
            key=request_key(row['method'],row['url'],row['query']);self.attempts[key]+=1
            if row['ok']: self.cache[key]=(ROOT/row['file'],row['sha256'],str(self.manifest.relative_to(ROOT)))

    def request(self,name,method,url,**kwargs):
        query={k:v for k,v in kwargs.items() if k in ['params','data']};key=request_key(method,url,query)
        if key in self.cache:
            path,digest,manifest=self.cache[key]
            if sha(path) != digest: raise ValueError('Changed cached receipt: '+str(path))
            reference=dict(method=method,url=url,query=query,file=str(path.relative_to(ROOT)),sha256=digest,manifest_file=manifest)
            if reference not in self.reused:
                self.reused.append(reference);dump(PUB/'cache_reuse.json',self.reused)
            return path
        while self.attempts[key] < self.budget['attempts']:
            if len(self.receipts) >= self.budget['maximum_requests']: raise ValueError('Request budget exhausted')
            if url.lower().endswith('.pdf') and len(list(self.directory.glob('*.pdf'))) >= self.budget['max_documents']:
                raise ValueError('Document budget exhausted')
            row=dict(name=name,method=method,url=url,query=query,attempt=self.attempts[key]+1,
                requested_at=datetime.now(timezone.utc).isoformat(),ok=False)
            try:
                response=SESSION.request(method,url,timeout=(5,self.budget['timeout_seconds']),**kwargs)
                suffix='.pdf' if response.content.startswith(b'%PDF') else '.bin'
                path=self.directory/(name+'__'+uuid.uuid4().hex[:12]+suffix);path.write_bytes(response.content)
                row.update(status_code=response.status_code,final_url=response.url,file=str(path.relative_to(ROOT)),
                    sha256=sha(path),bytes=len(response.content),ok=response.status_code == 200)
            except requests.RequestException as exc: row['error']=str(exc)[:500]
            self.receipts.append(row);self.attempts[key]+=1;dump(self.manifest,self.receipts)
            if row['ok']:
                self.cache[key]=(path,row['sha256'],str(self.manifest.relative_to(ROOT)));return path
        raise ValueError('HTTP attempts exhausted: '+name)

    def announcements(self,event,org_id):
        found=[];total=None;receipts=[]
        for page in range(1,self.budget['max_pages_per_query']+1):
            payload=dict(pageNum=str(page),pageSize=str(self.budget['page_size']),column='szse',tabName='fulltext',plate='',
                stock=event['symbol'][2:]+','+org_id,searchkey=self.budget['query_keyword'],secid='',category=self.budget['query_category'],trade='',
                seDate=event['query_start']+'~'+event['query_end'],sortName='time',sortType='asc',isHLtitle='true')
            token=hashlib.sha256((event['symbol']+event['ex_date']).encode()).hexdigest()[:12]
            path=self.request('query_'+token+'_'+str(page),'POST','https://www.cninfo.com.cn/new/hisAnnouncement/query',data=payload)
            value=json.loads(path.read_text());announcements=value.get('announcements') or []
            reported=value['totalAnnouncement']
            if type(reported) is not int or reported < 0 or (total is not None and total != reported):
                raise ValueError('Invalid/changed directory total')
            total=reported;receipts.append(dict(file=str(path.relative_to(ROOT)),sha256=sha(path),page=page,total=total))
            if len(announcements) > self.budget['page_size']: raise ValueError('Oversized directory page')
            for raw in announcements:
                date=pd.Timestamp(raw['announcementTime'],unit='ms',tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d')
                if raw['secCode'] != event['symbol'][2:] or not event['query_start'] <= date <= event['query_end']:
                    raise ValueError('Wrong issuer/publication clock')
                title=html.unescape(re.sub('<[^>]+>','',raw['announcementTitle']))
                if not isinstance(raw['adjunctUrl'],str): raise ValueError('Missing official document path')
                adjunct=raw['adjunctUrl'].lstrip('/')
                if not adjunct.startswith('finalpage/'): raise ValueError('Unexpected official document path')
                found.append(dict(symbol=event['symbol'],announcement_id=str(raw['announcementId']),published_date=date,title=title,
                    url='https://static.cninfo.com.cn/'+adjunct,query_receipt_file=str(path.relative_to(ROOT)),query_receipt_sha256=sha(path)))
            if page*self.budget['page_size'] >= total: break
        if len(found) != total or len({r['announcement_id'] for r in found}) != len(found):
            raise ValueError('Incomplete/duplicate announcement pagination')
        return found,receipts

    def document(self,row):
        path=self.request('pdf_'+row['announcement_id'],'GET',row['url'])
        if not path.read_bytes().startswith(b'%PDF'): raise ValueError('HTTP200 non-PDF')
        reader=PdfReader(path)
        if not reader.pages: raise ValueError('Empty PDF')
        pages=[p.extract_text() or '' for p in reader.pages]
        text_path=DATA/'text'/(sha(path)+'.json');text_path.parent.mkdir(exist_ok=True)
        dump(text_path,dict(pages=pages,source_sha256=sha(path)))
        return dict(row,file=str(path.relative_to(ROOT)),sha256=sha(path),text_file=str(text_path.relative_to(ROOT)),
            text_sha256=sha(text_path),pages=len(pages),download_ok=True,primary_reviewed=False)


def relevant(title,budget):
    return any(w in title for w in budget['title_subjects']) and any(w in title for w in budget['title_actions'])


def collect():
    spec=checked_spec();DATA.mkdir(exist_ok=True);PUB.mkdir(exist_ok=True)
    lock=(DATA/'collection.lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    collector=Collector(spec)
    ids={r['code']:r['orgId'] for r in json.loads((ROOT/spec['stock_map_file']).read_text())['stockList']}
    events=pd.read_csv(ROOT/spec['event_file'],dtype=str).fillna('').to_dict('records')
    outcomes=json.loads((PUB/'collection.json').read_text()) if (PUB/'collection.json').exists() else []
    documents=json.loads((PUB/'documents.json').read_text()) if (PUB/'documents.json').exists() else []
    done={(r['symbol'],r['ex_date']) for r in outcomes};docs={r['announcement_id']:r for r in documents}
    if len(done) != len(outcomes) or len(docs) != len(documents): raise ValueError('Duplicate checkpoint identity')
    for event in events:
        if (event['symbol'],event['ex_date']) in done: continue
        result=dict(event,ok=False,query_primary_verified=False,document_ids=[])
        try:
            rows,receipts=collector.announcements(event,ids[event['symbol'][2:]])
            selected=[r for r in rows if relevant(r['title'],collector.budget)]
            result.update(query_ok=True,announcements=rows,query_receipts=receipts,selected_document_count=len(selected))
            for row in selected:
                doc=docs.get(row['announcement_id'])
                if doc is None:
                    try: doc=collector.document(row)
                    except (ValueError,KeyError,TypeError,PdfReadError) as exc: doc=dict(row,download_ok=False,error=str(exc)[:500])
                    docs[row['announcement_id']]=doc;documents.append(doc);dump(PUB/'documents.json',documents)
                result['document_ids'].append(row['announcement_id'])
            result.update(ok=bool(selected) and all(docs[i]['download_ok'] for i in result['document_ids']),
                status='COLLECTED_UNREVIEWED' if selected and all(docs[i]['download_ok'] for i in result['document_ids']) else 'DOCUMENT_FAILURE' if selected else 'NO_MATCHING_DOCUMENT')
        except (ValueError,KeyError,TypeError) as exc: result.update(query_ok=False,status='QUERY_FAILURE',error=str(exc)[:500])
        outcomes.append(result);dump(PUB/'collection.json',outcomes)
        progress=dict(processed=len(outcomes),expected=len(events),complete=len(outcomes)==len(events),
            status_counts=dict(Counter(r['status'] for r in outcomes)),network_requests=len(collector.receipts),
            documents=len(documents),downloaded_documents=sum(r['download_ok'] for r in documents),
            model_unchanged=True,qualified_win_rate=None,updated_at=datetime.now(timezone.utc).isoformat())
        dump(PUB/'collection_progress.json',progress)
        print('COLLECT',len(outcomes),'/',len(events),event['symbol'],event['ex_date'],result['status'],len(result['document_ids']),
            'http',len(collector.receipts),'pdf',sum(r['download_ok'] for r in documents),flush=True)
    return outcomes,documents


if __name__ == '__main__': collect()
