"""Check genuine closed capital tables across alternate report layouts."""
from collections import Counter
from datetime import datetime, timezone
import logging
import re
import subprocess
import sys

import pymupdf
from pypdf import PdfReader

from run_cash_conservation_v139 import ROOT, read, sha, write
from review_common_cohort_record_dates import page_text, evidence
from review_closed_capital_reports import MOVEMENTS, normalize

LINEAR = re.compile(
    r'(?:项目)?期初余额本次变动增减[^股份]{0,18}期末余额'
    r'发行新股送股公积金转股其他小计股份总数'
    r'(?P<balance>[\d,]+(?:\.00)?)[-—–]{0,5}(?P=balance)'
    r'(?=其他说明|\d{1,3}[、.]其他权益工具)')
EMPTY = {'', '-', '—', '–', '0', '0.00'}


def options(path, printed_report):
    with pymupdf.open(ROOT/path) as document:
        for index,page in enumerate(document):
            heading=normalize(page.get_text())
            if not all(word in heading for word in ('期初余额','期末余额','公积金转股','股份总数')):
                continue
            raw=printed_report.pages[index].extract_text() or ''
            source,offsets=page_text(raw)
            for line in LINEAR.finditer(source):
                if '单位:元' not in source[max(0,line.start()-35):line.start()]:
                    continue
                amount=line['balance']
                digits=re.sub(r'\D','',amount)
                for table in page.find_tables().tables:
                    cells=[[normalize(cell) for cell in row] for row in table.extract()]
                    if len(cells)!=3:
                        continue
                    first, middle, total=cells
                    if first.count('期初余额')!=1 or first.count('期末余额')!=1:
                        continue
                    begin,end=first.index('期初余额'),first.index('期末余额')
                    if begin>=end or '股份总数' not in total[:begin]:
                        continue
                    if [cell for cell in middle[begin+1:end] if cell]!=MOVEMENTS:
                        continue
                    if any(cell not in EMPTY for cell in total[begin+1:end]):
                        continue
                    if any(re.sub(r'\D','',total[i])!=digits for i in (begin,end)):
                        continue
                    yield dict(capital_shares=int(amount.split('.')[0].replace(',','')),
                               page=index+1,rows=cells,bbox=list(table.bbox),
                               linear_quote=evidence(raw,offsets,index+1,line))


def run(protocol):
    spec=read(protocol)
    if (ROOT/protocol).read_bytes()!=subprocess.check_output(['git','show','HEAD:'+protocol],cwd=ROOT):
        raise ValueError('Capital layout review was not registered')
    for path,digest in spec['frozen_sha256'].items():
        if sha(path)!=digest:
            raise ValueError(path)
    rows=[]
    for item in read(spec['previous_audit'])['outcomes']:
        if item['approved_component_inference'] or not item['source_file']:
            continue
        path=item['source_file']
        assert sha(path)==item['source_sha256']
        doc=PdfReader(ROOT/path)
        cover=normalize(doc.pages[0].extract_text())
        year=item['report_period_end'][:4]
        title=year+('年半年度报告' if item['report_period_end'].endswith('06-30') else '年年度报告')
        code_re=re.compile(r'(?:公司|证券|股票)代码:?'+item['symbol'][2:]+r'(?!\d)')
        identities=[]
        for n,page in enumerate(doc.pages[:8],1):
            raw=page.extract_text() or ''
            normalized,offsets=page_text(raw)
            code=code_re.search(normalized)
            if code:
                identities.append(evidence(raw,offsets,n,code))
                break
        tables=list(options(path,doc)) if identities and title in cover else []
        reason=None if len(tables)==1 else (
            'REPORT_TITLE_OR_SECURITY_CODE_NOT_VERIFIED' if not identities or title not in cover else
            'NO_SINGLE_CLOSED_SHARE_CAPITAL_ROW')
        rows.append(dict(item,approved_component_inference=reason is None,reason=reason,
                         identity=identities[0] if identities else None,table=tables[0] if reason is None else None))
    path=ROOT/spec['output']
    path.parent.mkdir(parents=True,exist_ok=False)
    counts=Counter(row['reason'] or 'CLOSED_SHARE_CAPITAL_MOVEMENTS' for row in rows)
    write(path,dict(status='PASS_CAPITAL_LAYOUT_FOLLOWUP',protocol_sha256=sha(protocol),
        verified_at=datetime.now(timezone.utc).isoformat(),outcomes=rows,counts=dict(counts),qualified_win_rate=None))
    print(dict(counts))


if __name__=='__main__':
    logging.getLogger('pypdf').setLevel(logging.ERROR)
    run(sys.argv[1])
