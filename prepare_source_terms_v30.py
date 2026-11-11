"""Render immutable complete source pages for all preregistered review batches."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pymupdf
from pypdf import PdfReader

sys.path.append('/Users/diegozhou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages')
from PIL import Image

ROOT=Path(__file__).resolve().parent
SPEC=ROOT/'research/asr_v30_remaining_source_terms.json'
REGISTRATION='0b6d8e7'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_new(path,value):
    with path.open('x') as f:
        json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')


def checked_spec():
    raw=subprocess.check_output(['git','show',REGISTRATION+':'+str(SPEC.relative_to(ROOT))],cwd=ROOT)
    if SPEC.read_bytes()!=raw:raise ValueError('Changed full178 registration')
    spec=json.loads(raw)
    for file,digest in spec['frozen_sha256'].items():
        if sha(ROOT/file)!=digest:raise ValueError('Changed frozen input: '+file)
    return spec


def batch_scope(spec,batch_id):
    batch=next(b for b in spec['batches'] if b['batch_id']==batch_id)
    return batch,ROOT/'reports_v3/asr_v30'/batch_id,ROOT/'data_research/asr_v30'/batch_id


def prepare(batch_id):
    spec=checked_spec();batch,pub,data=batch_scope(spec,batch_id)
    pub.mkdir(parents=True,exist_ok=False);(data/'visual').mkdir(parents=True,exist_ok=False)
    events=json.loads((ROOT/spec['event_file']).read_text())
    docs={d['announcement_id']:d for d in json.loads((ROOT/spec['document_file']).read_text())}
    pack=[];sheets=[]
    for e in events:
        if e['index'] not in batch['event_indices']:continue
        references=[];flat=[]
        for ident in e['document_ids']:
            d=docs[ident]
            if sha(ROOT/d['source_file'])!=d['source_sha256']:raise ValueError('Changed PDF')
            texts=[p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
            if texts!=json.loads((ROOT/d['text_file']).read_text())['pages']:raise ValueError('Changed source text')
            pdf=pymupdf.open(ROOT/d['source_file']);pages=[]
            if len(pdf)!=len(texts):raise ValueError('Page count differs')
            for n,text in enumerate(texts,1):
                path=data/'visual'/(ident+'_p'+str(n)+'.png')
                if path.exists():raise ValueError('Do not overwrite page')
                pdf[n-1].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).save(path)
                page=dict(page=n,image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),text=text,text_sha256=hashlib.sha256(text.encode()).hexdigest())
                pages.append(page);flat.append({k:page[k] for k in ['page','image_file','image_sha256']}|dict(announcement_id=ident))
            references.append({k:d[k] for k in ['announcement_id','title','source_role','source_file','source_sha256']}|dict(pages=pages))
        pack.append({k:e[k] for k in ['index','symbol','record_date','ex_date','source_id']}|dict(documents=references,visual_reviewed=False))
        for start in range(0,len(flat),4):
            group=flat[start:start+4];images=[Image.open(ROOT/p['image_file']).convert('RGB') for p in group]
            w=max(im.width for im in images);h=max(im.height for im in images)
            canvas=Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
            for n,im in enumerate(images):canvas.paste(im,((n%2)*w,(n//2)*h))
            path=data/'visual'/('event_'+str(e['index'])+'_sheet_'+str(start//4+1)+'.png')
            if path.exists():raise ValueError('Do not overwrite reading sheet')
            canvas.save(path)
            sheets.append(dict(index=e['index'],image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),pages=group))
    if [e['index'] for e in pack]!=batch['event_indices']:raise ValueError('Changed selected scope')
    write_new(pub/'visual_pack.json',pack);write_new(pub/'reading_sheets.json',sheets)
    print(dict(batch_id=batch_id,events=len(pack),documents=sum(len(e['documents']) for e in pack),pages=sum(len(d['pages']) for e in pack for d in e['documents']),sheets=len(sheets)))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('batch_id');prepare(p.parse_args().batch_id)
