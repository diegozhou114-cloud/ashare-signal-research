"""Independently read closed-period share-capital movement tables."""
from collections import Counter
from datetime import datetime, timezone
import re
import subprocess
import sys

import pymupdf
from pypdf import PdfReader

from run_cash_conservation_v139 import ROOT, read, sha, write
from review_common_cohort_record_dates import page_text, evidence

MOVEMENTS = ['发行新股','送股','公积金转股','其他','小计']
CLOSED_TOTAL = re.compile(r'期初余额本次变动增减[^股份]{0,18}期末余额'
    r'发行新股送股公积金转股其他小计股份总数'
    r'(?P<balance>[\d,]+(?:\.00)?)(?P=balance)其他说明:无')


def normalize(value):
    return page_text(value or '')[0]


def closed_tables(file):
    original=PdfReader(ROOT/file)
    with pymupdf.open(ROOT/file) as report:
        for index,page in enumerate(report):
            text=normalize(page.get_text())
            if '股本' not in text or not all(word in text for word in ('公积金转股','期初余额','股份总数')):
                continue
            raw=original.pages[index].extract_text() or ''
            source,offsets=page_text(raw)
            linear=list(CLOSED_TOTAL.finditer(source))
            if len(linear)!=1:
                continue
            balance=linear[0]['balance']
            digit_balance=re.sub(r'\D','',balance)
            for table in page.find_tables().tables:
                rows=[[normalize(cell) for cell in row] for row in table.extract()]
                if len(rows)!=3:
                    continue
                header,types,total=rows
                if header.count('期初余额')!=1 or header.count('期末余额')!=1:
                    continue
                start,end=header.index('期初余额'),header.index('期末余额')
                if start>=end or '股份总数' not in total[:start]:
                    continue
                if [cell for cell in types[start+1:end] if cell]!=MOVEMENTS:
                    continue
                if any(total[start+1:end]):
                    continue
                if re.sub(r'\D','',total[start])!=digit_balance or re.sub(r'\D','',total[end])!=digit_balance:
                    continue
                yield dict(page=index+1,capital_shares=int(balance.split('.')[0].replace(',','')),
                    table_bbox=list(table.bbox),table_rows=rows,
                    movement_columns=MOVEMENTS,linear_quote=evidence(raw,offsets,index+1,linear[0]))


def run(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Changed registered capital report scope')
    for name,digest in spec['frozen_sha256'].items():
        if sha(name)!=digest:
            raise ValueError('Changed capital source: '+name)
    plan=read(spec['pdf_protocol'])
    receipt=read(spec['pdf_receipt'])
    assert receipt['protocol_sha256']==sha(spec['pdf_protocol'])
    responses={r['announcement_id']:r for r in receipt['results']}
    rows=[]
    for doc in plan['documents']:
        response=responses[doc['announcement_id']]
        assert response['url']==doc['url']
        file=response['response']['file'] if response['ok'] else None
        tables=[]
        if file:
            assert sha(file)==response['response']['sha256']
            tables=list(closed_tables(file))
        for target in doc['candidate_events']:
            catalog=read(target['catalog'])
            assert sha(target['catalog'])==target['catalog_sha256']
            assert catalog['directory_complete'] and target['symbol']==doc['symbol']==catalog['symbol']
            assert target['ex_date']<=target['report_period_end']<doc['published_date']
            reason=None
            cover=''
            if not file:
                reason='ORIGINAL_UNAVAILABLE'
            else:
                cover=normalize(PdfReader(ROOT/file).pages[0].extract_text())
                code=doc['symbol'][2:]
                year=target['report_period_end'][:4]
                title=year+('年半年度报告' if target['report_type']=='half_year' else '年年度报告')
                if (title not in cover or not re.search(r'(?:公司|证券|股票)代码:?'+code+r'(?!\d)',cover)):
                    reason='CAPITAL_REPORT_COVER_SCOPE_MISMATCH'
                elif len(tables)!=1:
                    reason='NO_SINGLE_CLOSED_NO_MOVEMENT_TABLE'
            rows.append(dict(symbol=doc['symbol'],ex_date=target['ex_date'],
                event_key=doc['symbol']+':'+target['ex_date'],report_publication=doc['published_date'],
                report_period_end=target['report_period_end'],source_file=file,
                source_sha256=response['response']['sha256'] if file else None,
                approved_component_inference=reason is None,reason=reason,table=tables[0] if reason is None else None))
    target=ROOT/spec['output']
    target.parent.mkdir(parents=True,exist_ok=False)
    write(target,dict(status='PASS_CLOSED_CAPITAL_TABLE_CHECK',protocol_sha256=sha(protocol),
        verified_at=datetime.now(timezone.utc).isoformat(),outcomes=rows,
        counts=dict(Counter(row['reason'] or 'CLOSED_SHARE_CAPITAL_MOVEMENTS' for row in rows)),qualified_win_rate=None))
    print(len(rows),'document/event pairs',sum(row['approved_component_inference'] for row in rows),'closed no-movement tables')


if __name__=='__main__':
    run(sys.argv[1])
