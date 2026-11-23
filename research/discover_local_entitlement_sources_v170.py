"""Find outstanding historical dates with matching, hash-bound issuer originals."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
ISSUER = r'(?:证券|股票)代码[：:]?(\d{6})(?!\d)'
IMPLEMENTATION = re.compile(r'(?:权益分派|利润分配|分红派息|现金分红)[^。]{0,45}实施公告')
RECORD = r'(?:A股|Ａ股)?股权登记日(?:为)?[:：]?(\d{4})年(\d{1,2})月(\d{1,2})日'
EX = r'(?:A股|Ａ股)?除(?:权(?:[（(](?:除)?息[）)]|及除息|除息)?|息)日(?:为)?[:：]?(\d{4})年(\d{1,2})月(\d{1,2})日'


def read(path):
    return json.loads((ROOT/path).read_bytes())


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def parse_dates(expression, text):
    values=set()
    for occurrence in re.findall(expression,text):
        try:
            values.add(date(*map(int,occurrence)).isoformat())
        except ValueError:
            continue
    return values


def metadata_rows(path):
    payload = read(path)
    if isinstance(payload,dict):
        payload=payload.get('documents') or payload.get('results') or []
    for index,row in enumerate(payload):
        if not isinstance(row,dict):
            continue
        document = row.get('document') or row
        if not isinstance(document,dict):
            continue
        loc = document.get('source_file') or document.get('file')
        digest = document.get('source_sha256') or document.get('sha256')
        if not isinstance(loc,str) or not loc.lower().endswith('.pdf') or not digest:
            continue
        if any(not isinstance(document.get(field),str) for field in ('symbol','title','published_date')):
            continue
        yield index,document,loc,digest


def run(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered entitlement census')
    for name,digest in spec['frozen_sha256'].items():
        if sha(name)!=digest:
            raise ValueError('Changed entitlement census source: '+name)
    queue=pd.read_csv(ROOT/spec['queue'])
    gaps=queue.loc[queue.reason.eq('RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT')].sort_values(['date','symbol'])
    if len(gaps)!=spec['expected_date_gaps'] or gaps.duplicated(['date','symbol']).any():
        raise ValueError('Changed unresolved registration-date universe')
    by_symbol=defaultdict(list)
    for row in gaps.to_dict('records'):
        by_symbol[row['symbol']].append(row)
    windows={}
    no_match=Counter()
    for metadata_file in spec['metadata_files']:
        for index,doc,source,digest in metadata_rows(metadata_file):
            symbol=doc['symbol']
            if symbol not in by_symbol or not IMPLEMENTATION.search(doc['title']):
                continue
            published=date.fromisoformat(doc['published_date'])
            eligible=[r for r in by_symbol[symbol] if timedelta(0)<=date.fromisoformat(r['date'])-published<=timedelta(days=45)]
            if not eligible:
                continue
            if not (ROOT/source).is_file() or sha(source)!=digest:
                no_match['locally_missing_or_different_sha']+=1
                continue
            key=(symbol,str(doc['announcement_id']),digest)
            item=windows.setdefault(key,dict(symbol=symbol,announcement_id=key[1],source_file=source,
                source_sha256=digest,title=doc['title'],published_date=doc['published_date'],
                gap_dates=sorted({r['date'] for r in eligible}),metadata=[]))
            item['metadata'].append(dict(file=metadata_file,row=index))
    supported=[]
    for item in sorted(windows.values(),key=lambda x:(min(x['gap_dates']),x['symbol'],x['published_date'],x['announcement_id'])):
        try:
            pages=[p.extract_text() or '' for p in PdfReader(ROOT/item['source_file']).pages]
        except (ValueError, OSError) as error:
            no_match[type(error).__name__]+=1
            continue
        if not pages:
            no_match['no_extractable_pages']+=1
            continue
        first=''.join(pages[0].split())
        if item['symbol'][2:] not in re.findall(ISSUER,first[:650]):
            no_match['issuer_identity_uncertain']+=1
            continue
        text=''.join(''.join(p.split()) for p in pages)
        records=parse_dates(RECORD,text)
        ex_dates=parse_dates(EX,text)
        exact=sorted(set(item['gap_dates']) & ex_dates)
        if len(records)!=1 or len(ex_dates)!=1 or len(exact)!=1:
            no_match['ambiguous_or_nonmatching_named_dates']+=1
            continue
        record,=records
        ex,=exact
        if not item['published_date']<=record<ex:
            no_match['invalid_publication_record_ex_order']+=1
            continue
        supported.append(dict(**item,record_date_candidate=record,ex_date_candidate=ex,
            pages_with_date_phrases=[i for i,p in enumerate(pages,1)
                if parse_dates(RECORD,''.join(p.split())) or parse_dates(EX,''.join(p.split()))],
            status='ORIGINAL_TEXT_MATCH_NEEDS_PRIMARY_REVIEW'))
    leads=defaultdict(list)
    for item in supported:
        leads[(item['ex_date_candidate'],item['symbol'])].append(item)
    queue_rows=[]
    for gap in gaps.to_dict('records'):
        rows=leads.get((gap['date'],gap['symbol']),[])
        dates=sorted({r['record_date_candidate'] for r in rows})
        queue_rows.append(dict(**gap,matches=len(rows),candidate_record_dates=dates,
            review_priority='LOCAL_PRIMARY_TEXT_MATCH' if len(dates)==1 else 'CONFLICT' if dates else 'NEW_ORIGINAL_NEEDED'))
    target=ROOT/spec['output']
    target.parent.mkdir(parents=True,exist_ok=True)
    result=dict(phase=spec['phase'],protocol_sha256=sha(protocol),generated_at=datetime.now(timezone.utc).isoformat(),
        full_unresolved_date_denominator=len(gaps),pdfs_reparsed=len(windows),metadata_files=len(spec['metadata_files']),
        local_exact_named_date_documents=len(supported),date_keys_with_local_leads=len(leads),
        unique_record_date_leads=sum(len({r['record_date_candidate'] for r in v})==1 for v in leads.values()),
        unresolved_local_screen_reasons=dict(no_match),ordered_gaps=queue_rows,documents=supported,
        actual_dates_certified=0,account_results_changed=0,qualified_win_rate=None)
    with target.open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    print({k:v for k,v in result.items() if k not in ('ordered_gaps','documents')})


if __name__=='__main__':
    run(sys.argv[1])
