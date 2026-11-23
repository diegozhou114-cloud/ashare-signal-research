"""Extract and render every preselected local PDF; no financial certification."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pymupdf as fitz
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
def read(path): return json.loads((ROOT / path).read_text())


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for name,digest in spec['frozen_sha256'].items(): assert sha(name) == digest,name
    documents = read(spec['selected_documents'])
    output,public = ROOT / spec['data_directory'],ROOT / spec['report_directory']
    if output.exists() or public.exists(): raise FileExistsError('Write-once page packet')
    output.mkdir(parents=True);public.mkdir(parents=True)
    rows=[]
    for doc in documents:
        source=ROOT / doc['source_file']
        assert sha(source) == doc['source_sha256']
        identifier=doc['announcement_id']
        texts=[p.extract_text() or '' for p in PdfReader(source).pages]
        pages=[]
        with fitz.open(source) as pdf:
            assert len(pdf) == len(texts)
            for index,page in enumerate(pdf):
                text_file=output / f'{identifier}_{index+1}.txt'
                with text_file.open('x') as handle: handle.write(texts[index])
                visual=output / f'{identifier}_{index+1}.png'
                page.get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False).save(visual)
                pages.append(dict(page=index+1,text_file=str(text_file.relative_to(ROOT)),text_sha256=sha(text_file),
                    visual_file=str(visual.relative_to(ROOT)),visual_sha256=sha(visual),visually_reviewed=False))
        sheets=[]
        for start in range(0,len(pages),4):
            with fitz.open() as sheet:
                page=sheet.new_page(width=1200,height=1734)
                for offset,record in enumerate(pages[start:start+4]):
                    left=7+(offset%2)*600;top=24+(offset//2)*867
                    page.insert_image(fitz.Rect(left,top,left+586,top+826),filename=str(ROOT / record['visual_file']))
                    page.insert_text((left,top-8),f'{identifier} page {record["page"]}',fontsize=10)
                target=output / f'{identifier}_sheet_{start//4+1}.png'
                page.get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False).save(target)
            sheets.append(dict(file=str(target.relative_to(ROOT)),sha256=sha(target),pages=[p['page'] for p in pages[start:start+4]]))
        rows.append(dict(document=doc,pages=pages,reading_sheets=sheets))
    manifest=dict(status='V116A_ALL_SELECTED_PAGES_EXTRACTED_RENDERED_NOT_REVIEWED',
        finished_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),documents=rows,
        source_pdfs=len(rows),source_pages=sum(len(r['pages']) for r in rows),new_http_requests=0,
        financial_facts_certified=0,new_account_replays=0,qualified_win_rate=None)
    with (public / 'page_manifest.json').open('x') as handle:
        json.dump(manifest,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps({k:v for k,v in manifest.items() if k!='documents'},ensure_ascii=False))


if __name__=='__main__':run(sys.argv[1])
