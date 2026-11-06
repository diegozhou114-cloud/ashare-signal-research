"""Explicit serial discovery/materialization; every request has a local receipt."""
import argparse
import json
from pathlib import Path

import pandas as pd
from pypdf import PdfReader

from asr_evidence_v10 import DATA,PUB,query_announcements,request_receipt
from asr_reference_ingest import ROOT,dump,sha


def discover():
    table=pd.read_csv(PUB/'exit_attempts.csv',parse_dates=['entry_date','last_source_date'])
    records=[]
    for symbol,g in table.groupby('symbol',sort=True):
        start=(g.entry_date.min()-pd.Timedelta(days=100)).strftime('%Y-%m-%d')
        end=min(g.last_source_date.max()+pd.Timedelta(days=365),pd.Timestamp('2026-10-23')).strftime('%Y-%m-%d')
        for word in ['终止上市','退市整理','实施']:
            value=dict(symbol=symbol,keyword=word,start=start,end=end,ok=False)
            try:value.update(ok=True,rows=query_announcements(symbol,word,start,end))
            except ValueError as exc:value['error']=str(exc)
            records.append(value);dump(DATA/'announcement_discovery.json',records)
    return records


def actions():
    from py_mini_racer import MiniRacer
    from akshare.datasets import get_ths_js
    x=pd.read_csv(PUB/'event_priority.csv');late=pd.read_csv(PUB/'overdue_all_costs.csv')
    symbols=sorted(set(x.loc[x.record_date.isna(),'symbol'])|set(late.symbol))
    js=MiniRacer();js.eval(Path(get_ths_js('cninfo.js')).read_text());results=[]
    for symbol in symbols:
        value=dict(symbol=symbol,ok=False,primary_verified=False)
        try:
            p,r=request_receipt('actions_'+symbol,'POST','https://webapi.cninfo.com.cn/api/sysapi/p_sysapi1139',
                params={'scode':symbol[2:]},headers={'Accept-Enckey':js.call('getResCode1'),
                'Referer':'http://webapi.cninfo.com.cn/','User-Agent':'Mozilla/5.0'})
            rows=json.loads(p.read_text())['records']
            value.update(ok=True,source_rows=rows,rows=len(rows),receipt_sha256=r['sha256'],
                receipt_file=str(p.relative_to(ROOT)),empty_is_not_no_actions=not rows)
        except (ValueError,KeyError) as exc:value['error']=str(exc)
        results.append(value);dump(DATA/'new_action_candidates.json',results)
        print('ACTIONS',len(results),'/',len(symbols),symbol,value['ok'],flush=True)
    return results


def materialize_reviewed():
    reviewed=json.loads((ROOT/'research/asr_v10_reviewed_evidence.json').read_text())
    references={ref['announcement_id']:ref for group in ['exit_cases','share_lineages','corporate_actions']
                for item in reviewed[group] for ref in item['primary_refs']}
    for id,ref in references.items():
        rows=json.loads((DATA/'http/manifest.json').read_text()) if (DATA/'http/manifest.json').exists() else []
        existing=next((r for r in rows if r.get('ok') and r['url']==ref['url'] and r['sha256']==ref['sha256']),None)
        p=DATA/'http'/existing['file'] if existing else request_receipt('reviewed_'+id,'GET',ref['url'])[0]
        if sha(p)!=ref['sha256']:raise ValueError('Reviewed primary changed')
        text='\n'.join('PAGE '+str(i+1)+'\n'+(page.extract_text() or '') for i,page in enumerate(PdfReader(p).pages))
        p.with_suffix('.txt').write_text(text)
    return len(references)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('phase',choices=['discover','actions','reviewed'])
    args=parser.parse_args()
    {'discover':discover,'actions':actions,'reviewed':materialize_reviewed}[args.phase]()
