"""Collect the two preregistered barriers from CNINFO and SZSE, without PnL."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader
from pypdf.errors import PdfReadError

import collect_primary_repair_v34 as transport

ROOT = Path(__file__).resolve().parent
PUB = ROOT/'reports_v3/asr_v49'
DATA = ROOT/'data_research/asr_v49'
SPEC = 'research/asr_v49_collection_plan.json'


def selected(title, rules):
    distribution = any(s in title for s in rules['issuer_subjects']) and any(a in title for a in rules['issuer_actions'])
    approval = '2012' in title and '年度股东大会' in title and '决议' in title
    return distribution or approval


class Collector(transport.Collector):
    def __init__(self, spec):
        super().__init__(spec)
        self.old = [(m, r) for m in spec['cache_manifests'] for r in json.loads((ROOT/m).read_text())]
        self.reuse_path = PUB/'cache_reuse.json'
        self.reused = []
        transport.save(self.path, self.records)
        transport.save(self.reuse_path, self.reused)

    def request(self, name, method, url, data=None):
        match = next(((m,r) for m,r in self.old if r['key']==[method,url,data] and r.get('status_code')==200),None)
        if match:
            manifest,receipt = match
            path = ROOT/receipt['file']
            assert transport.sha(path)==receipt['sha256']
            reused = dict(key=receipt['key'],file=receipt['file'],sha256=receipt['sha256'],prior_manifest=manifest,new_http_request=False)
            if reused not in self.reused:
                self.reused.append(reused)
                transport.save(self.reuse_path,self.reused)
            return path
        return super().request(name,method,url,data)

    def exchange_directory(self, event):
        found,receipts,total = [],[],None
        for page in range(1,self.budget['max_pages_per_issuer']+1):
            body = dict(seDate=[event['query_start'],event['query_end']],stock=[event['symbol'][2:]],
                channelCode=['listedNotice_disc'],pageSize=50,pageNum=page)
            payload = json.dumps(body,ensure_ascii=False,separators=(',',':'))
            self.session.headers.update({'Referer':'https://www.szse.cn/','Content-Type':'application/json'})
            path = self.request(f"szse_{event['index']}_{page}",'POST',self.budget['szse_endpoint'],payload)
            value = json.loads(path.read_bytes())
            reported,rows = value['announceCount'],value.get('data') or []
            assert type(reported) is int and reported>=0 and (total is None or total==reported)
            total = reported
            assert len(rows)==min(50,max(0,total-(page-1)*50))
            found.extend(rows)
            receipts.append(dict(file=str(path.relative_to(ROOT)),sha256=transport.sha(path),page=page,total=total))
            if page*50>=total:
                break
        assert len(found)==total
        assert len({str(r['id']) for r in found})==len(found)
        normalized=[]
        for row in found:
            day = row['publishTime'][:10]
            assert row['secCode']==[event['symbol'][2:]] and event['query_start']<=day<=event['query_end']
            assert row['attachPath'].startswith('/disc/')
            normalized.append(dict(symbol=event['symbol'],announcement_id=str(row['annId']),published_date=day,
                title=row['title'],url='https://disc.static.szse.cn'+row['attachPath'],raw=row))
        return dict(index=event['index'],symbol=event['symbol'],channel='szse',query_start=event['query_start'],
            query_end=event['query_end'],total_raw_rows=total,announcements=normalized,receipts=receipts,complete=True)


def run():
    assert not PUB.exists(),'Preserve any earlier collection artifacts'
    commit = subprocess.check_output(['git','log','-1','--format=%H','--',SPEC],cwd=ROOT,text=True).strip()
    assert (ROOT/SPEC).read_bytes()==subprocess.check_output(['git','show',commit+':'+SPEC],cwd=ROOT)
    spec = json.loads((ROOT/SPEC).read_text())
    for path,digest in spec['input_sha256'].items():assert transport.sha(ROOT/path)==digest,path
    transport.PUB,transport.DATA=PUB,DATA
    collector = Collector(spec)
    orgs = {r['code']:r['orgId'] for r in json.loads((ROOT/spec['collection']['stock_map_file']).read_text())['stockList']}
    directories,chosen=[],[]
    for channel in ['cninfo','szse']:
        for event in spec['events']:
            try:
                collector.session.headers.update({'Referer':'https://www.cninfo.com.cn/'})
                collector.session.headers.pop('Content-Type',None)
                directory = (collector.directory(event,orgs[event['symbol'][2:]]) if channel=='cninfo'
                    else collector.exchange_directory(event))
                directory['channel']=channel
                chosen.extend(dict(r,channel=channel) for r in directory['announcements'] if selected(r['title'],spec['collection']))
            except (AssertionError,ValueError,KeyError,TypeError) as exc:
                directory=dict(index=event['index'],symbol=event['symbol'],channel=channel,complete=False,error=repr(exc))
            directories.append(directory)
            transport.save(PUB/'directories.json',directories)
            print('DIRECTORY',channel,event['symbol'],directory['complete'],len(chosen),'selected cumulative',flush=True)
    collector.session.headers.pop('Content-Type',None)
    documents=[]
    for row in sorted(chosen,key=lambda r:(r['published_date'],r['symbol'],r['channel'],r['announcement_id'])):
        document=dict(row,source_reviewed=False)
        try:
            collector.session.headers['Referer']='https://www.szse.cn/' if row['channel']=='szse' else 'https://www.cninfo.com.cn/'
            path=collector.request('pdf_'+row['channel']+'_'+row['announcement_id'],'GET',row['url'])
            assert path.read_bytes().startswith(b'%PDF'),'Non-PDF response preserved without execution'
            pages=[dict(page=i+1,text=p.extract_text() or '') for i,p in enumerate(PdfReader(path).pages)]
            assert pages
            document.update(source_file=str(path.relative_to(ROOT)),source_sha256=transport.sha(path),pages=pages,source_available=True)
        except (AssertionError,ValueError,KeyError,TypeError,PdfReadError) as exc:
            document.update(source_available=False,error=repr(exc))
        documents.append(document)
        transport.save(PUB/'documents.json',documents)
        print('DOCUMENT',row['channel'],row['announcement_id'],document['source_available'],flush=True)
    result=dict(phase='v49-targeted-source-collection-only',registration_commit=commit,
        expected_directories=4,complete_directories=sum(d['complete'] for d in directories),selected_documents=len(documents),
        available_documents=sum(d['source_available'] for d in documents),network_requests=len(collector.records),
        reused_exact_responses=len(collector.reused),status_counts=dict(Counter(str(r.get('status_code',r['state'])) for r in collector.records)),
        source_reviewed=False,new_market_replay=False,qualified_win_rate=None)
    transport.save(PUB/'collection_summary.json',result)
    print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=='__main__':
    run()
