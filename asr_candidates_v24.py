"""Uniform amended discovery. Initial collector, inputs and outcomes stay frozen."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import fcntl
import hashlib
import html
import json
import re
import subprocess

import pandas as pd
from pypdf.errors import PdfReadError

from asr_reference_ingest import ROOT, dump, sha
from asr_collect_candidates_v24 import Collector, DATA, PUB, checked_spec, relevant

AMENDMENT = ROOT/'research/asr_v24_source_discovery_amendment.json'
AMENDMENT_COMMIT = '267ae96'


def amended_spec():
    spec = deepcopy(checked_spec())
    original = subprocess.check_output(['git','show',AMENDMENT_COMMIT+':'+str(AMENDMENT.relative_to(ROOT))],cwd=ROOT)
    if AMENDMENT.read_bytes() != original: raise ValueError('Changed discovery amendment')
    amendment = json.loads(original)
    for group in ['initial_sha256','original_input_sha256']:
        for name,digest in amendment[group].items():
            if sha(ROOT/name) != digest: raise ValueError('Changed discovery input: '+name)
    spec['collection']['title_subjects'] += amendment['title_subject_additions']
    spec['collection']['title_actions'] += amendment['title_action_additions']
    return spec


class AmendedCollector(Collector):
    def announcements(self,event,org_id):
        rows=[];receipts=[];seen={};aliases=[];total=None;raw_count=0
        for page in range(1,self.budget['max_pages_per_query']+1):
            payload=dict(pageNum=str(page),pageSize=str(self.budget['page_size']),column='szse',tabName='fulltext',plate='',
                stock=event['symbol'][2:]+','+org_id,searchkey=self.budget['query_keyword'],secid='',category=self.budget['query_category'],trade='',
                seDate=event['query_start']+'~'+event['query_end'],sortName='time',sortType='asc',isHLtitle='true')
            token=hashlib.sha256((event['symbol']+event['ex_date']).encode()).hexdigest()[:12]
            path=self.request('query_'+token+'_'+str(page),'POST','https://www.cninfo.com.cn/new/hisAnnouncement/query',data=payload)
            value=json.loads(path.read_text());items=value.get('announcements') or [];reported=value['totalAnnouncement']
            if type(reported) is not int or reported < 0 or (total is not None and total != reported):
                raise ValueError('Invalid/changed directory total')
            total=reported;receipt=dict(file=str(path.relative_to(ROOT)),sha256=sha(path),page=page,total=total,raw_rows=len(items))
            receipts.append(receipt)
            if len(items) > self.budget['page_size']: raise ValueError('Oversized directory page')
            for index,raw in enumerate(items):
                raw_count+=1
                date=pd.Timestamp(raw['announcementTime'],unit='ms',tz='UTC').tz_convert('Asia/Shanghai').strftime('%Y-%m-%d')
                if raw['secCode'] != event['symbol'][2:] or not event['query_start'] <= date <= event['query_end']:
                    raise ValueError('Wrong issuer/publication clock')
                identity=str(raw['announcementId']);position=dict(page=page,row=index,file=receipt['file'],sha256=receipt['sha256'])
                if identity in seen:
                    first,first_position=seen[identity]
                    if raw != first: raise ValueError('Conflicting duplicate announcement metadata: '+identity)
                    aliases.append(dict(announcement_id=identity,first=first_position,alias=position,
                        all_raw_fields_equal=True,canonical_raw_sha256=hashlib.sha256(json.dumps(raw,ensure_ascii=False,sort_keys=True).encode()).hexdigest()))
                    continue
                seen[identity]=(raw,position)
                adjunct=raw['adjunctUrl']
                if not isinstance(adjunct,str) or not adjunct.lstrip('/').startswith('finalpage/'):
                    raise ValueError('Unexpected official document path')
                rows.append(dict(symbol=event['symbol'],announcement_id=identity,published_date=date,
                    title=html.unescape(re.sub('<[^>]+>','',raw['announcementTitle'])),
                    url='https://static.cninfo.com.cn/'+adjunct.lstrip('/'),
                    query_receipt_file=receipt['file'],query_receipt_sha256=receipt['sha256']))
            if page*self.budget['page_size'] >= total: break
        if raw_count != total: raise ValueError('Incomplete announcement pagination')
        if len(rows)+len(aliases) != raw_count: raise ValueError('Directory alias accounting mismatch')
        return rows,receipts,aliases


def collect_amended():
    spec=amended_spec()
    lock=(DATA/'collection.lock').open('w');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    collector=AmendedCollector(spec)
    ids={r['code']:r['orgId'] for r in json.loads((ROOT/spec['stock_map_file']).read_text())['stockList']}
    events=pd.read_csv(ROOT/spec['event_file'],dtype=str).fillna('').to_dict('records')
    path=PUB/'collection_revised.json';docpath=PUB/'documents_revised.json'
    outcomes=json.loads(path.read_text()) if path.exists() else []
    documents=json.loads(docpath.read_text()) if docpath.exists() else json.loads((PUB/'initial/documents.json').read_text())
    docs={r['announcement_id']:r for r in documents};done={(r['symbol'],r['ex_date']) for r in outcomes}
    if len(done)!=len(outcomes) or len(docs)!=len(documents): raise ValueError('Duplicate amended checkpoint')
    for event in events:
        if (event['symbol'],event['ex_date']) in done: continue
        result=dict(event,ok=False,query_primary_verified=False,document_ids=[],directory_aliases=[])
        try:
            rows,receipts,aliases=collector.announcements(event,ids[event['symbol'][2:]])
            selected=[r for r in rows if relevant(r['title'],collector.budget)]
            result.update(query_ok=True,announcements=rows,query_receipts=receipts,directory_aliases=aliases,selected_document_count=len(selected))
            for row in selected:
                doc=docs.get(row['announcement_id'])
                if doc is not None and any(doc[k]!=row[k] for k in ['symbol','url','published_date','title']):
                    raise ValueError('Conflicting document identity across windows')
                if doc is None:
                    try: doc=collector.document(row)
                    except (ValueError,KeyError,TypeError,PdfReadError) as exc: doc=dict(row,download_ok=False,error=str(exc)[:500])
                    docs[row['announcement_id']]=doc;documents.append(doc);dump(docpath,documents)
                result['document_ids'].append(row['announcement_id'])
            result.update(ok=bool(selected) and all(docs[i]['download_ok'] for i in result['document_ids']),
                status='COLLECTED_UNREVIEWED' if selected and all(docs[i]['download_ok'] for i in result['document_ids']) else 'DOCUMENT_FAILURE' if selected else 'NO_MATCHING_DOCUMENT')
        except (ValueError,KeyError,TypeError) as exc: result.update(query_ok=False,status='QUERY_FAILURE',error=str(exc)[:500])
        outcomes.append(result);dump(path,outcomes);dump(docpath,documents)
        progress=dict(processed=len(outcomes),expected=len(events),complete=len(outcomes)==len(events),
            status_counts=dict(Counter(r['status'] for r in outcomes)),network_requests=len(collector.receipts),
            documents=len(documents),downloaded_documents=sum(r['download_ok'] for r in documents),
            alias_rows=sum(len(r['directory_aliases']) for r in outcomes),model_unchanged=True,qualified_win_rate=None,
            updated_at=datetime.now(timezone.utc).isoformat())
        dump(PUB/'collection_revised_progress.json',progress)
        if len(outcomes)%25==0 or result['status']!='COLLECTED_UNREVIEWED': print('REVISED',len(outcomes),result['status'],progress,flush=True)
    return outcomes,documents


if __name__ == '__main__': collect_amended()
