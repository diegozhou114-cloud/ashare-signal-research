"""Retain unavailable associated sources and resume verified partial renders."""
import hashlib
import io
import json

from prepare_source_terms_v30 import ROOT, checked_spec, batch_scope, sha, write_new, pymupdf, PdfReader, Image


def preserve(path, data):
    if path.exists():
        assert path.read_bytes() == data, ('Changed existing render',str(path))
    else:
        with path.open('xb') as f: f.write(data)


def prepare():
    spec = checked_spec(); batch,pub,data = batch_scope(spec,'batch03')
    amendment = json.loads((ROOT/'research/asr_v30_batch03_format_handling.json').read_text())
    assert amendment['event_indices'] == batch['event_indices'] and amendment['network_requests_allowed'] == 0
    for file,digest in json.loads((pub/'preparation_failure.json').read_text())['existing_generated_files'].items():
        assert sha(ROOT/file) == digest
    if (pub/'visual_pack.json').exists(): raise ValueError('Do not overwrite completed pack')
    sources = {d['announcement_id']:d for d in json.loads((ROOT/spec['document_file']).read_text())}
    pack = []; sheets = []
    for e in json.loads((ROOT/spec['event_file']).read_text()):
        if e['index'] not in batch['event_indices']: continue
        docs = []; flat = []
        for ident in e['document_ids']:
            d = sources[ident]
            if 'source_file' not in d:
                assert e['index'] == 80 and ident == amendment['failed_announcement_id'] and d['error'] == 'HTTP200 non-PDF'
                docs.append(dict(d,source_available=False,review_status='FORMAT_FAILURE_UNREVIEWABLE',pages=[])); continue
            assert sha(ROOT/d['source_file']) == d['source_sha256']
            texts = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
            assert texts == json.loads((ROOT/d['text_file']).read_text())['pages']
            pages = []
            with pymupdf.open(ROOT/d['source_file']) as pdf:
                assert len(pdf) == len(texts)
                for n,text in enumerate(texts,1):
                    path = data/'visual'/(ident+'_p'+str(n)+'.png')
                    preserve(path,pdf[n-1].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).tobytes('png'))
                    p = dict(page=n,image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),text=text,text_sha256=hashlib.sha256(text.encode()).hexdigest())
                    pages.append(p);flat.append({k:p[k] for k in ['page','image_file','image_sha256']}|dict(announcement_id=ident))
            docs.append({k:d[k] for k in ['announcement_id','title','source_role','source_file','source_sha256']}|dict(pages=pages,source_available=True))
        pack.append({k:e[k] for k in ['index','symbol','record_date','ex_date','source_id']}|dict(documents=docs,visual_reviewed=False,all_associated_documents_readable=all(d['source_available'] for d in docs)))
        for start in range(0,len(flat),4):
            group = flat[start:start+4];images = [Image.open(ROOT/p['image_file']).convert('RGB') for p in group]
            w,h = max(im.width for im in images),max(im.height for im in images)
            canvas = Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
            for n,im in enumerate(images):canvas.paste(im,((n%2)*w,(n//2)*h))
            buf = io.BytesIO();canvas.save(buf,format='PNG')
            path = data/'visual'/('event_'+str(e['index'])+'_sheet_'+str(start//4+1)+'.png');preserve(path,buf.getvalue())
            sheets.append(dict(index=e['index'],image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),pages=group))
    assert [e['index'] for e in pack] == batch['event_indices']
    write_new(pub/'visual_pack.json',pack);write_new(pub/'reading_sheets.json',sheets)
    print(dict(events=len(pack),associated_documents=sum(len(e['documents']) for e in pack),readable_pdfs=sum(d['source_available'] for e in pack for d in e['documents']),
        unreadable_documents=sum(not d['source_available'] for e in pack for d in e['documents']),pages=sum(len(d['pages']) for e in pack for d in e['documents']),sheets=len(sheets)))


if __name__ == '__main__': prepare()
