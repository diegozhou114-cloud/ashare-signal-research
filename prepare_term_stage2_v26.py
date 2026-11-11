"""Render all source pages for the second, fixed-order issuer-term review batch."""
import json
import subprocess
import sys
import hashlib
from pathlib import Path
import pymupdf
from pypdf import PdfReader
sys.path.append('/Users/diegozhou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages')
from PIL import Image

ROOT=Path(__file__).resolve().parent
PUB=ROOT/'reports_v3/asr_v26/stage2'
DATA=ROOT/'data_research/asr_v26/stage2'
SPEC='research/asr_v26_stage2_review.json'
REGISTRATION='9c6e4ec'


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def checked_spec():
    raw=subprocess.check_output(['git','show',REGISTRATION+':'+SPEC],cwd=ROOT)
    assert (ROOT/SPEC).read_bytes()==raw,'Changed stage2 registration'
    spec=json.loads(raw)
    for p,h in spec['frozen_sha256'].items():assert sha(ROOT/p)==h,('Changed frozen input',p)
    return spec


def prepare():
    spec=checked_spec();PUB.mkdir(exist_ok=False);(DATA/'visual').mkdir(parents=True,exist_ok=False)
    events=json.loads((ROOT/spec['event_file']).read_text())
    docs={d['announcement_id']:d for d in json.loads((ROOT/spec['document_file']).read_text())}
    pack=[];sheets=[]
    for e in events:
        if e['index'] not in spec['stage2_event_indices']:continue
        references=[];flat=[]
        for identity in e['document_ids']:
            d=docs[identity];assert sha(ROOT/d['source_file'])==d['source_sha256']
            texts=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
            assert texts==json.loads((ROOT/d['text_file']).read_text())['pages']
            pdf=pymupdf.open(ROOT/d['source_file']);assert len(pdf)==len(texts);pages=[]
            for n,text in enumerate(texts,1):
                path=DATA/'visual'/(identity+'_p'+str(n)+'.png')
                assert not path.exists();pdf[n-1].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).save(path)
                p=dict(page=n,image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),text=text,text_sha256=hashlib.sha256(text.encode()).hexdigest())
                pages.append(p);flat.append({k:p[k] for k in ['page','image_file','image_sha256']}|dict(announcement_id=identity))
            references.append({k:d[k] for k in ['announcement_id','title','source_role','source_file','source_sha256']}|dict(pages=pages))
        pack.append({k:e[k] for k in ['index','symbol','record_date','ex_date','source_id']}|dict(documents=references,visual_reviewed=False))
        for start in range(0,len(flat),4):
            group=flat[start:start+4];images=[Image.open(ROOT/p['image_file']).convert('RGB') for p in group]
            w=max(i.width for i in images);h=max(i.height for i in images)
            canvas=Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
            for n,im in enumerate(images):canvas.paste(im,((n%2)*w,(n//2)*h))
            path=DATA/'visual'/('event_'+str(e['index'])+'_sheet_'+str(start//4+1)+'.png');assert not path.exists();canvas.save(path)
            sheets.append(dict(index=e['index'],image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),pages=group))
    for name,data in [('visual_pack.json',pack),('reading_sheets.json',sheets)]:
        (PUB/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n')
    print(dict(events=len(pack),documents=sum(len(e['documents']) for e in pack),pages=sum(len(d['pages']) for e in pack for d in e['documents']),sheets=len(sheets)))


if __name__=='__main__':prepare()
