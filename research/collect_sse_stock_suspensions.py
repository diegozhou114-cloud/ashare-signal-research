"""Collect original SSE stock suspension rows from the public trading notice page."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys

import requests
from requests.adapters import HTTPAdapter

from asr_forward_v53 import current_session
from run_cash_conservation_v139 import ROOT, read, sha, write

URL = 'https://query.sse.com.cn/commonSoaQuery.do'
REFERER = 'https://www.sse.com.cn/disclosure/dealinstruc/suspension/stock/'


def parameters(task):
    return {'isPagination':'true','pageHelp.pageSize':'25','pageHelp.pageNo':'1',
            'sqlId':'GW_PL_JYTS_TFPXX','productCode':task['symbol'][2:],'keyWords':'',
            'startStopDate':task['start'].replace('-',''),'endStopDate':task['end'].replace('-',''),
            'callback':'asrSuspension'}


def rows_from_response(body, task):
    doc=json.loads(body)
    rows=doc['result']
    page=doc['pageHelp']
    if doc.get('actionErrors') or doc.get('fieldErrors') or rows != page['data']:
        raise ValueError('SSE rejected or inconsistently displayed the request')
    total=page['total']
    if type(total) is not int or not 0<=total<=25 or len(rows or [])!=total or str(page['pageNo'])!='1':
        raise ValueError('Incomplete SSE stock suspension response')
    if total and int(page['pageCount'])!=1:
        raise ValueError('Extra SSE stock suspension pages')
    if (not isinstance(rows,list) or any(row['productCode']!=task['symbol'][2:] for row in rows)
            or len({(row['startStopDate'],row['controlType'],row['type']) for row in rows})!=len(rows)):
        raise ValueError('Wrong or duplicate SSE suspension record')
    return rows


def collect(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered exchange request')
    for file,digest in spec['frozen_sha256'].items():
        if sha(file)!=digest:
            raise ValueError('Changed input: '+file)
    now=datetime.now(timezone.utc)
    if spec.get('after_close_day'):
        current_session(spec['after_close_day'],now)
    tasks=spec['tasks']
    if (len(tasks)!=spec['maximum_requests'] or len({t['symbol'] for t in tasks})!=len(tasks)
            or any(not re.fullmatch(r'sh6\d{5}',t['symbol']) for t in tasks)):
        raise ValueError('Invalid fixed SSE stock request set')
    output,public=ROOT/spec['data_directory'],ROOT/spec['report_directory']
    output.mkdir(parents=True,exist_ok=False)
    public.mkdir(parents=True,exist_ok=False)
    headers={'Referer':REFERER,'User-Agent':'Mozilla/5.0','Accept':'application/json,text/javascript,*/*'}
    results=[]
    with requests.Session() as session:
        session.mount('https://',HTTPAdapter(max_retries=0))
        for task in tasks:
            request=parameters(task)
            item=dict(task,params=request,url=URL,started_at=datetime.now(timezone.utc).isoformat(),ok=False)
            raw=output/(task['symbol']+'.json')
            try:
                with session.get(URL,params=request,headers=headers,timeout=(3,8),allow_redirects=False,stream=True) as reply:
                    item.update(http_status=reply.status_code,server_date=reply.headers.get('Date'))
                    if reply.status_code!=200:
                        raise ValueError('Unexpected SSE HTTP code')
                    payload=bytearray()
                    for piece in reply.iter_content(32768):
                        payload.extend(piece)
                        if len(payload)>1048576:
                            raise ValueError('SSE response exceeds 1 MiB')
                    with raw.open('xb') as stream:
                        stream.write(payload)
                item.update(source_file=str(raw.relative_to(ROOT)),source_sha256=sha(raw))
                item.update(ok=True,rows=rows_from_response(payload,task))
            except (requests.RequestException,ValueError,KeyError,TypeError) as error:
                item.update(ok=False,error=str(error))
            item['finished_at']=datetime.now(timezone.utc).isoformat()
            results.append(item)
    out=public/'collection.json'
    write(out,dict(protocol_sha256=sha(protocol),results=results,maximum_requests=len(tasks),
        observed_at=datetime.now(timezone.utc).isoformat(),authoritative_quote_or_fill_claimed=False))
    print(out,[(r['symbol'],r['ok'],len(r.get('rows',[]))) for r in results])


if __name__=='__main__':
    collect(sys.argv[1])
