"""Reconcile changes outside the bonus-share and capital-transfer columns."""
from decimal import Decimal
import logging
import re
import sys
from unittest.mock import patch

import pymupdf

import review_capital_report_layouts as review
from review_common_cohort_record_dates import page_text, evidence
from run_cash_conservation_v139 import ROOT

ROW = '期末余额发行新股送股公积金转股其他小计股份总数'
NUMBER = re.compile(r'[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.00)?')


def cell_text(page, box):
    if box is None:
        return ''
    fragment = page.get_text('rawdict',clip=pymupdf.Rect(box))
    letters = [char for block in fragment['blocks'] for line in block.get('lines', ())
               for span in line['spans'] for char in span['chars'] if not char['c'].isspace()]
    return review.normalize(''.join(char['c'] for char in sorted(letters,key=lambda char:char['bbox'][0])))


def options(path, printed_report):
    with pymupdf.open(ROOT/path) as document:
        for index, page in enumerate(document):
            heading=review.normalize(page.get_text())
            if not all(word in heading for word in ('期初余额','期末余额','公积金转股','股份总数')):
                continue
            raw=printed_report.pages[index].extract_text() or ''
            source,offsets=page_text(raw)
            if ROW not in source:
                continue
            for table in page.find_tables().tables:
                rows=[[review.normalize(cell) for cell in row] for row in table.extract()]
                if len(rows)!=3:
                    continue
                first, middle, total=rows
                if first.count('期初余额')!=1 or first.count('期末余额')!=1:
                    continue
                begin,end=first.index('期初余额'),first.index('期末余额')
                controls={title:i for i,title in enumerate(middle[begin+1:end],begin+1) if title}
                if list(controls)!=review.MOVEMENTS or '股份总数' not in total[:begin]:
                    continue
                coords=table.rows[-1].cells
                text=[cell_text(page,coords[i]) for i in (begin,*controls.values(),end)]
                values=[]
                for cell in text:
                    if cell in review.EMPTY:
                        values.append(Decimal(0))
                    elif NUMBER.fullmatch(cell):
                        values.append(Decimal(cell.replace(',','')))
                    else:
                        break
                if len(values)!=7:
                    continue
                opening,issued,bonus,transfer,other,subtotal,closing=values
                if not (opening>0 and closing>0 and bonus==transfer==0 and (issued or other)
                        and issued+other==subtotal and opening+subtotal==closing):
                    continue
                pattern = re.compile(re.escape(ROW+''.join(text)) +
                                     r'(?=其他说明|\d{1,3}[、.]其他权益工具)')
                matches=list(pattern.finditer(source))
                if len(matches)!=1:
                    continue
                line=matches[0]
                if '单位:元' not in source[max(0,line.start()-65):line.start()]:
                    continue
                yield dict(page=index+1,capital_before=int(opening),capital_after=int(closing),
                           other_movements=dict(issued=int(issued),other=int(other),subtotal=int(subtotal)),
                           table_rows=rows,exact_cells=text,bbox=list(table.bbox),
                           linear_quote=evidence(raw,offsets,index+1,line))


if __name__=='__main__':
    logging.getLogger('pypdf').setLevel(logging.ERROR)
    with patch.object(review,'options',options):
        review.run(sys.argv[1])
