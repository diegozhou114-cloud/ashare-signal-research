"""Verify Shanghai A-share dates from PDF cell geometry and original catalogues."""
from datetime import date, datetime, timezone
import json
import subprocess
import sys
import unicodedata
from zoneinfo import ZoneInfo

import pymupdf

from verify_great_wall_cash_v148 import ROOT, match, read, sha

SHANGHAI = ZoneInfo('Asia/Shanghai')
HEAD = ['股份类别','股权登记日','最后交易日','除权(息)日']
EXTRA = ['新增无限售条件流通股份上市日','现金红利发放日']


def cell(value):
    return unicodedata.normalize('NFKC',''.join((value or '').split()))


def dated(value):
    return date(*map(int,value.split('/'))).isoformat()


def page_tables(page):
    results = []
    for table in page.find_tables().tables:
        rows = table.extract()
        if not rows:
            continue
        headers = [cell(v) for v in rows[0]]
        if headers[:4]!=HEAD or not headers[4:] or any(v not in EXTRA for v in headers[4:]):
            continue
        candidates = [[cell(v) for v in row] for row in rows[1:] if row and cell(row[0])=='A股']
        if len(candidates)!=1:
            raise ValueError('Missing or duplicate A-share table row')
        values=candidates[0]
        if len(values)!=len(headers) or values[2] not in ('-','—','–'):
            raise ValueError('Malformed A-share date row')
        terms=dict(zip(headers,values,strict=True))
        results.append(dict(record_date=dated(terms['股权登记日']),ex_date=dated(terms['除权(息)日']),
            share_listing_date=dated(terms[EXTRA[0]]) if EXTRA[0] in terms else None,
            cash_payment_date=dated(terms[EXTRA[1]]) if EXTRA[1] in terms else None,
            headers=headers,a_share_cells=values,bbox=list(table.bbox),other_share_rows=len(rows)-2))
    return results


def refreshed_catalog(refresh, code):
    plan = read(refresh['protocol'])
    receipt = read(refresh['collection'])
    assert receipt['protocol_sha256'] == sha(refresh['protocol'])
    assert plan['task']['symbol'] == 'sh'+code and receipt['directory_complete'] and receipt['source_stop'] is None
    wire = read(refresh['wire'])
    form = wire['data']
    assert wire['method'] == 'POST' and wire['status'] == 200 and wire['url'] == plan['endpoint']
    assert form['stock'] == code+','+plan['org_id'] and int(form['pageNum']) == receipt['http_requests'] == 1
    window = plan['task']['query_start']+'~'+plan['task']['query_end']
    assert form['seDate'] == window and sha(wire['file']) == wire['sha256']
    rows = read(wire['file'])['announcements']
    assert len(rows) == len({r['announcementId'] for r in rows}) == receipt['total']
    return rows, window


def run(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered table-date evidence')
    for name,digest in spec['frozen_sha256'].items():
        if sha(name)!=digest:
            raise ValueError('Changed original evidence: '+name)
    leads=read(spec['census'])['leads']
    assert len(leads)==len(spec['targets'])==32
    manifest=read(spec['http_manifest'])
    metadata={n:read(n) for n in spec['metadata_files']}
    events, rejected=[],[]
    for lead,target in zip(leads,spec['targets'],strict=True):
        code=lead['symbol'][2:]
        assert target['id']==lead['id']
        meta=metadata[target['metadata_file']][target['metadata_row']]
        assert (meta['announcement_id'],meta['symbol'],meta['published_date'],meta['sha256'],meta['file'])==(
            lead['id'],lead['symbol'],lead['published_date'],lead['sha256'],lead['original'])
        assert meta['download_ok'] and sha(meta['file'])==meta['sha256']
        rows=[]
        count,window=None,None
        for number,index in enumerate(target['request_rows'],1):
            req=manifest[index]
            form=req['query']['data']
            assert req['ok'] and req['status_code']==200 and req['method']=='POST'
            assert req['url']=='https://www.cninfo.com.cn/new/hisAnnouncement/query'
            assert form['stock'].split(',')[0]==code and int(form['pageNum'])==number
            window=window or form['seDate']
            assert form['seDate']==window and sha(req['file'])==req['sha256']
            raw=read(req['file'])
            count=count or raw['totalAnnouncement']
            assert raw['totalAnnouncement']==count and raw['hasMore'] is (number<len(target['request_rows']))
            rows.extend(raw['announcements'])
        catalogue_origin = 'archived'
        if len(rows)!=count or len({r['announcementId'] for r in rows})!=count:
            refresh = spec.get('refreshed_catalogues',{}).get(lead['symbol'])
            if not refresh:
                rejected.append(dict(symbol=lead['symbol'],ex_date=lead['ex_date'],
                    reason='ARCHIVED_DIRECTORY_PAGINATION_INCOMPLETE',advertised=count,
                    received=len(rows),unique_announcements=len({r['announcementId'] for r in rows})))
                continue
            rows,window = refreshed_catalog(refresh,code)
            catalogue_origin = 'refreshed'
        announcement,=[r for r in rows if r['announcementId']==lead['id']]
        assert announcement['secCode']==code and meta['url']=='https://static.cninfo.com.cn/'+announcement['adjunctUrl']
        assert datetime.fromtimestamp(announcement['announcementTime']/1000,SHANGHAI).date().isoformat()==meta['published_date']
        start,end=window.split('~')
        assert start<=lead['published_date']<=lead['record_date']<lead['ex_date']<=end
        corrections=[r for r in rows if datetime.fromtimestamp(r['announcementTime']/1000,SHANGHAI).date().isoformat()>=lead['published_date']
            and any(x in r['announcementTitle'] for x in ('更正','修订','取消分派','补充公告','调整股权登记'))
            and any(x in r['announcementTitle'] for x in ('权益分派','利润分配','分红派息','转增股本','除息','除权'))]
        if corrections:
            rejected.append(dict(symbol=lead['symbol'],ex_date=lead['ex_date'],
                reason='POTENTIAL_RELEVANT_CORRECTION',ids=[r['announcementId'] for r in corrections]))
            continue
        found=[]
        with pymupdf.open(ROOT/lead['original']) as pdf:
            identity,_=match(pdf[0].get_text(),r'(?:证券|股票)代码[:：]?'+code)
            for i in sorted({r['page'] for r in lead['matching_original_rows']}):
                found.extend(dict(page=i,**entry) for entry in page_tables(pdf[i-1]))
        cells=('page','record_date','ex_date','share_listing_date','cash_payment_date')
        # The independent parsers can repeat an identical row differently, but
        # every page and date role must agree and conflicting rows are rejected.
        geometric_rows = {tuple(row[k] for k in cells) for row in found}
        linear_rows = {tuple(row[k] for k in cells) for row in lead['matching_original_rows']}
        assert geometric_rows == linear_rows, lead['symbol']
        assert found and all(x['record_date']==lead['record_date'] and x['ex_date']==lead['ex_date'] for x in found)
        events.append(dict(symbol=lead['symbol'],event_key=lead['symbol']+':'+lead['ex_date'],
            record_date=lead['record_date'],ex_date=lead['ex_date'],primary_announcement_id=lead['id'],
            primary_announcement_date=lead['published_date'],primary_source_file=lead['original'],
            primary_source_sha256=lead['sha256'],catalogue_window=window,catalogue_origin=catalogue_origin,identity=dict(page=1,**identity),
            verified_a_share_rows=found,terms_complete=False,historical_pit_certified=False))
    for image,digest in spec['reviewed_table_crops'].items():
        assert sha(image)==digest
    out=ROOT/spec['output']
    out.parent.mkdir(parents=True,exist_ok=True)
    with out.open('x') as f:
        json.dump(dict(status='PASS_V179_SPATIAL_A_SHARE_TABLE_AND_ORIGINAL_RECEIPT_REVIEW',verified_at=datetime.now(timezone.utc).isoformat(),
            protocol_sha256=sha(protocol),verified_date_events=events,unresolved_leads=rejected,
            geometry_matched_documents=len(events),manually_checked_layouts=len(spec['reviewed_table_crops']),
            qualified_win_rate=None),f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write('\n')
    print('Verified A-share issuer dates',len(events),'potential correction conflicts',len(rejected))


if __name__=='__main__':
    run(sys.argv[1])
