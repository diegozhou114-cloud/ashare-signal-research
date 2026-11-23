"""Verify every exact-date lead from the local announcement census."""
from datetime import date, datetime, timezone
import json
import re
import subprocess
import sys
from zoneinfo import ZoneInfo

from pypdf import PdfReader

from verify_great_wall_cash_v148 import ROOT, match, read, sha

SHANGHAI = ZoneInfo('Asia/Shanghai')
DATE = r'(\d{4})年(\d{1,2})月(\d{1,2})日'
V24_DOCS = 'reports_v3/asr_v24/documents.json'


def iso(groups):
    return date(*map(int,groups)).isoformat()


def run(protocol):
    spec = read(protocol)
    assert (ROOT/protocol).read_bytes() == subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT)
    for name,digest in spec['frozen_sha256'].items():
        assert sha(name)==digest,name
    leads = read(spec['local_census'])['documents']
    assert len(leads) == len(spec['targets']) == 6
    metadata = read(V24_DOCS)
    manifest = read(spec['http_manifest'])
    events = []
    for lead,target in zip(leads,spec['targets'],strict=True):
        assert target['id']==lead['announcement_id'] and target['symbol']==lead['symbol']
        pdf_path=lead['source_file']
        original=metadata[target['metadata_row']]
        assert (original['announcement_id'],original['symbol'],original['file'],original['sha256']) == (
            lead['announcement_id'],lead['symbol'],pdf_path,lead['source_sha256'])
        assert original['download_ok'] and sha(pdf_path)==original['sha256']
        raw_rows, expected_count, query_window = [], None, None
        for number,index in enumerate(target['request_rows'],1):
            req=manifest[index]
            form=req['query']['data']
            assert req['ok'] and req['status_code']==200 and req['method']=='POST'
            assert req['url']=='https://www.cninfo.com.cn/new/hisAnnouncement/query'
            assert form['stock'].split(',')[0]==lead['symbol'][2:] and int(form['pageNum'])==number
            query_window=query_window or form['seDate']
            assert form['seDate']==query_window
            assert sha(req['file'])==req['sha256']
            data=read(req['file'])
            expected_count=expected_count or data['totalAnnouncement']
            assert data['totalAnnouncement']==expected_count
            assert data['hasMore'] is (number<len(target['request_rows']))
            raw_rows.extend(data['announcements'])
        assert len(raw_rows)==len({r['announcementId'] for r in raw_rows})==expected_count
        start,end=query_window.split('~')
        record,ex=lead['record_date_candidate'],lead['ex_date_candidate']
        assert start<=original['published_date']<=record<ex<=end
        raw,=[r for r in raw_rows if r['announcementId']==lead['announcement_id']]
        assert raw['secCode']==lead['symbol'][2:] and original['url']=='https://static.cninfo.com.cn/'+raw['adjunctUrl']
        assert datetime.fromtimestamp(raw['announcementTime']/1000,SHANGHAI).date().isoformat()==lead['published_date']
        for item in raw_rows:
            if datetime.fromtimestamp(item['announcementTime']/1000,SHANGHAI).date().isoformat()<lead['published_date']:
                continue
            title=item['announcementTitle']
            touches_distribution=any(w in title for w in ('分红','权益分派','利润分配','除权','除息'))
            assert not (touches_distribution and any(w in title for w in ('更正','补充','取消','调整股权登记')))
        source = PdfReader(ROOT/pdf_path)
        page1=source.pages[0].extract_text() or ''
        identity,_=match(page1,r'(?:证券|股票)代码[：:]?'+re.escape(lead['symbol'][2:]))
        text=source.pages[1].extract_text() or ''
        rq,rm=match(text,r'股权登记日(?:为)?[:：]?'+DATE)
        xq,xm=match(text,r'除权除息日(?:为)?[:：]?'+DATE)
        eq,em=match(text,r'截[止至]'+DATE+r'下午深圳证券交易所收市后')
        assert (iso(rm.groups()),iso(xm.groups()),iso(em.groups()))==(record,ex,record)
        assert sha(target['render'])==target['render_sha256']
        events.append(dict(symbol=lead['symbol'],record_date=record,ex_date=ex,
            event_key=lead['symbol']+':'+ex,primary_announcement_id=lead['announcement_id'],
            primary_announcement_date=lead['published_date'],primary_source_file=pdf_path,
            primary_source_sha256=lead['source_sha256'],verified_catalogue_window=query_window,
            date_refs=[dict(page=1,**identity),*(dict(page=2,**q) for q in (rq,xq,eq))],
            terms_complete=False,historical_pit_certified=False))
    out=ROOT/spec['output']
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x') as f:
        json.dump(dict(status='PASS_V171_SIX_EXACT_ARCHIVED_RECORD_DATES',verified_at=datetime.now(timezone.utc).isoformat(),
            protocol_sha256=sha(protocol),verified_date_events=events,qualified_win_rate=None),f,ensure_ascii=False,indent=2)
        f.write('\n')
    print('Verified original record dates',len(events))


if __name__=='__main__':
    run(sys.argv[1])
