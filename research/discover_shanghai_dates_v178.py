"""Screen current historical gaps for a named A-share row in archived SSE PDFs."""
from collections import defaultdict
from datetime import date, datetime, timezone
import json
import re
import subprocess
import sys

import pandas as pd
from pypdf import PdfReader

from discover_local_entitlement_sources_v170 import ROOT, ISSUER, metadata_rows, read, sha

STAMP = r'(\d{4}/\d{1,2}/\d{1,2})'
ROW = re.compile(r'股份类别股权登记日最后交易日?除权（息）日'
    r'(?P<listing>新增无限售条件流通股份上市日)?(?P<payment>现金红利发放日)?'
    r'[ＡA]股(?P<record>'+STAMP+r')[－—-](?P<ex>'+STAMP+r')'
    r'(?P<tail>(?:'+STAMP+r'){0,2})(?![\d/])')


def exact_date(stamp):
    return date(*map(int,stamp.split('/'))).isoformat()


def dates_from_page(text):
    text=''.join(text.split())
    result=[]
    for m in ROW.finditer(text):
        listing=bool(m['listing'])
        payment=bool(m['payment'])
        if not listing and not payment:
            continue
        tail=re.findall(STAMP,m['tail'])
        if len(tail)!=listing+payment:
            continue
        values=[exact_date(x) for x in [m['record'],m['ex'],*tail]]
        if not values[0]<values[1] or any(day<values[1] for day in values[2:]):
            continue
        result.append(dict(record_date=values[0],ex_date=values[1],
            share_listing_date=values[2] if listing else None,
            cash_payment_date=values[-1] if payment else None,compact_table_quote=m.group()))
    return result


def run(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Unregistered Shanghai source census')
    for name,digest in spec['frozen_sha256'].items():
        if sha(name)!=digest:
            raise ValueError('Changed census input '+name)
    table=pd.read_csv(ROOT/spec['queue'])
    gaps=table.loc[table.reason.eq('RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT')].sort_values(['date','symbol'])
    assert len(gaps)==spec['expected_gaps']
    keys=defaultdict(set)
    for row in gaps.itertuples():
        if row.symbol.startswith('sh'):
            keys[row.symbol].add(row.date)
    candidates={}
    for metadata in spec['metadata_files']:
        for index,item,original,digest in metadata_rows(metadata):
            if item['symbol'] not in keys or not re.search(r'权益分派实施公告|转增股本实施公告',item['title']):
                continue
            published=date.fromisoformat(item['published_date'])
            eligible={d for d in keys[item['symbol']] if 0<=(date.fromisoformat(d)-published).days<=45}
            if not eligible or not (ROOT/original).is_file() or sha(original)!=digest:
                continue
            identity=(item['symbol'],str(item['announcement_id']),digest)
            entry=candidates.setdefault(identity,dict(symbol=item['symbol'],id=identity[1],
                published_date=item['published_date'],title=item['title'],original=original,sha256=digest,
                eligible_ex_dates=sorted(eligible),metadata_rows=[]))
            entry['metadata_rows'].append(dict(file=metadata,row=index))
    leads=[]
    for entry in candidates.values():
        reader=PdfReader(ROOT/entry['original'])
        pages=[p.extract_text() or '' for p in reader.pages]
        identity=''.join(pages[0].split())[:550]
        if entry['symbol'][2:] not in re.findall(ISSUER,identity):
            continue
        occurrences=[dict(page=n,**d) for n,text in enumerate(pages,1) for d in dates_from_page(text)]
        clean=[x for x in occurrences if x['ex_date'] in entry['eligible_ex_dates']
               and entry['published_date']<=x['record_date']]
        signatures={tuple(x[k] for k in ('record_date','ex_date','share_listing_date','cash_payment_date'))
                    for x in occurrences}
        if not clean or len(signatures)!=1:
            continue
        leads.append(dict(**entry,record_date=clean[0]['record_date'],ex_date=clean[0]['ex_date'],
            matching_original_rows=clean,pending_primary_visual_review=True))
    leads.sort(key=lambda x:(x['ex_date'],x['symbol'],x['id']))
    target=ROOT/spec['output'];target.parent.mkdir(parents=True,exist_ok=True)
    with target.open('x') as f:
        json.dump(dict(phase=spec['phase'],generated_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),
            full_record_date_gap_count=len(gaps),shanghai_gap_count=sum(map(len,keys.values())),
            original_pdfs_reparsed=len(candidates),exact_table_leads=len(leads),leads=leads,
            dates_verified=0,account_results_changed=0,qualified_win_rate=None),f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write('\n')
    print('Originals',len(candidates),'exact A-share table leads',len(leads))


if __name__=='__main__':
    run(sys.argv[1])
