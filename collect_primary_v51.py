"""Bounded official-source collection for the newly observed600277 interruption."""
from collections import Counter
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
from urllib.parse import urlencode

from pypdf import PdfReader
from pypdf.errors import PdfReadError
import collect_primary_repair_v34 as transport
from collect_primary_v49 import Collector as CachedCollector
import collect_primary_v49 as old_collector

ROOT=Path(__file__).resolve().parent
PUB=ROOT/'reports_v3/asr_v51'
DATA=ROOT/'data_research/asr_v51'
SPEC='research/asr_v51_collection_plan.json'


def selected(title,rules):
    return (any(word in title for word in rules['issuer_subjects']+rules['correction_titles']) or
        ('2012' in title and '年度股东大会' in title and '决议' in title) or
        ('2012' in title and ('年度报告摘要' in title or '年报摘要' in title)))


class Collector(CachedCollector):
    def sse_directory(self,event):
        found,receipts,total=[],[],None
        for page in range(1,self.budget['max_pages_per_issuer']+1):
            query=dict(jsonCallBack='asr_v51',isPagination='true',START_DATE=event['query_start'],END_DATE=event['query_end'],
                SECURITY_CODE=event['symbol'][2:],TITLE='',BULLETIN_TYPE='',stockType='',
                **{'pageHelp.pageSize':100,'pageHelp.cacheSize':1,'pageHelp.pageNo':page,'pageHelp.beginPage':page,'pageHelp.endPage':page})
            url=self.budget['sse_endpoint']+'?'+urlencode(query)
            self.session.headers['Referer']='https://www.sse.com.cn/'
            path=self.request('sse_directory_'+str(page),'GET',url)
            raw=path.read_text()
            assert raw.startswith('asr_v51(') and raw.endswith(')'),'Unexpected JSONP retained without execution'
            value=json.loads(raw[len('asr_v51('):-1])
            reported=value['pageHelp']['total']
            assert type(reported) is int and reported>=0 and (total is None or total==reported)
            total=reported
            assert value['pageHelp']['pageNo']==page and value['result']==value['pageHelp']['data']
            rows=[row for group in value['result'] for row in group]
            assert len(rows)==min(100,max(0,total-(page-1)*100))
            found.extend(rows)
            receipts.append(dict(file=str(path.relative_to(ROOT)),sha256=transport.sha(path),page=page,total=total))
            if page*100>=total:break
        assert len(found)==total and len({row['ORG_BULLETIN_ID'] for row in found})==len(found)
        normalized=[]
        for row in found:
            assert row['SECURITY_CODE']==event['symbol'][2:]
            assert event['query_start']<=row['SSEDATE']<=event['query_end']
            assert row['URL'].startswith('/disclosure/')
            normalized.append(dict(symbol=event['symbol'],announcement_id=str(row['ORG_BULLETIN_ID']),
                published_date=row['SSEDATE'],title=row['TITLE'],url='https://static.sse.com.cn'+row['URL'],raw=row))
        return dict(index=event['index'],symbol=event['symbol'],channel='sse',query_start=event['query_start'],
            query_end=event['query_end'],total_raw_rows=total,announcements=normalized,receipts=receipts,complete=True)


def run():
    assert not PUB.exists(),'Never overwrite prior collection'
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',SPEC],cwd=ROOT,text=True).strip()
    assert (ROOT/SPEC).read_bytes()==subprocess.check_output(['git','show',commit+':'+SPEC],cwd=ROOT)
    spec=json.loads((ROOT/SPEC).read_text())
    for path,digest in spec['input_sha256'].items():assert transport.sha(ROOT/path)==digest,path
    transport.PUB,transport.DATA=PUB,DATA
    old_collector.PUB=PUB
    collector=Collector(spec)
    orgs={r['code']:r['orgId'] for r in json.loads((ROOT/spec['collection']['stock_map_file']).read_text())['stockList']}
    directories,chosen=[],[]
    for channel in ['cninfo','sse']:
        event=spec['events'][0]
        try:
            collector.session.headers['Referer']='https://www.cninfo.com.cn/'
            directory=collector.directory(event,orgs[event['symbol'][2:]]) if channel=='cninfo' else collector.sse_directory(event)
            directory['channel']=channel
            chosen.extend(dict(r,channel=channel) for r in directory['announcements'] if selected(r['title'],spec['collection']))
        except (AssertionError,ValueError,KeyError,TypeError) as exc:
            directory=dict(index=event['index'],symbol=event['symbol'],channel=channel,complete=False,error=repr(exc))
        directories.append(directory);transport.save(PUB/'directories.json',directories)
        print('DIRECTORY',channel,directory['complete'],len(chosen),'selected cumulative',flush=True)
    documents=[]
    for row in sorted(chosen,key=lambda r:(r['published_date'],r['channel'],r['announcement_id'])):
        d=dict(row,source_reviewed=False)
        try:
            collector.session.headers['Referer']='https://www.sse.com.cn/' if row['channel']=='sse' else 'https://www.cninfo.com.cn/'
            path=collector.request('pdf_'+row['channel']+'_'+row['announcement_id'],'GET',row['url'])
            assert path.read_bytes().startswith(b'%PDF'),'Non-PDF retained without execution'
            pages=[dict(page=i+1,text=p.extract_text() or '') for i,p in enumerate(PdfReader(path).pages)]
            assert pages
            d.update(source_file=str(path.relative_to(ROOT)),source_sha256=transport.sha(path),pages=pages,source_available=True)
        except (AssertionError,ValueError,KeyError,TypeError,PdfReadError) as exc:d.update(source_available=False,error=repr(exc))
        documents.append(d);transport.save(PUB/'documents.json',documents)
        print('DOCUMENT',row['channel'],row['announcement_id'],d['source_available'],flush=True)
    result=dict(phase='v51-new-first-interruption-collection-only',registration_commit=commit,
        expected_directories=2,complete_directories=sum(d['complete'] for d in directories),selected_documents=len(documents),
        available_documents=sum(d['source_available'] for d in documents),network_requests=len(collector.records),
        status_counts=dict(Counter(str(r.get('status_code',r['state'])) for r in collector.records)),
        source_reviewed=False,new_market_replay=False,qualified_win_rate=None)
    transport.save(PUB/'collection_summary.json',result);print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=='__main__':run()
