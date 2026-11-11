"""Render every newly obtained, available issuer PDF in the registered batch."""
import json
from pathlib import Path
import sys

import pymupdf
from pypdf import PdfReader

from collect_primary_repair_v34 import ROOT, PUB, DATA, checked_spec, sha
from prepare_source_repair_v33 import write_new


def prepare():
    checked_spec()
    sys.path.append('/Users/diegozhou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages')
    from PIL import Image
    docs=json.loads((PUB/'documents.json').read_text())
    directory=DATA/'visual';directory.mkdir(exist_ok=False)
    pack=[];sheets=[]
    for source in docs:
        if not source['source_available'] or source['reused_frozen_pdf']:continue
        path=ROOT/source['source_file'];assert sha(path)==source['source_sha256']
        texts=[p.extract_text() or '' for p in PdfReader(path).pages]
        assert texts==[p['text'] for p in source['pages']]
        pages=[]
        with pymupdf.open(path) as pdf:
            assert len(pdf)==len(texts)
            for n,text in enumerate(texts,1):
                target=directory/(source['announcement_id']+'_p'+str(n)+'.png')
                pdf[n-1].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).save(target)
                pages.append(dict(page=n,text=text,image_file=str(target.relative_to(ROOT)),image_sha256=sha(target)))
        pack.append({k:source[k] for k in ['announcement_id','symbol','event_index','published_date','title','url','source_file','source_sha256']}|
                    dict(pages=pages,visual_reviewed=False))
        for start in range(0,len(pages),4):
            group=pages[start:start+4];images=[Image.open(ROOT/p['image_file']).convert('RGB') for p in group]
            w,h=max(im.width for im in images),max(im.height for im in images)
            canvas=Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
            for i,im in enumerate(images):canvas.paste(im,((i%2)*w,(i//2)*h))
            target=directory/(source['announcement_id']+'_sheet'+str(start//4+1)+'.png');canvas.save(target)
            sheets.append(dict(announcement_id=source['announcement_id'],event_index=source['event_index'],
                               pages=[p['page'] for p in group],image_file=str(target.relative_to(ROOT)),image_sha256=sha(target)))
    write_new(PUB/'new_visual_pack.json',pack);write_new(PUB/'new_reading_sheets.json',sheets)
    print(dict(new_pdfs=len(pack),new_pages=sum(len(d['pages']) for d in pack),sheets=len(sheets)))


if __name__=='__main__':
    prepare()
