"""Prepare every available frozen source page in the fixed v33 repair scope."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pymupdf
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent
PUB = ROOT/'reports_v3/asr_v33'
DATA = ROOT/'data_research/asr_v33'
SPEC = 'research/asr_v33_source_gap_repair.json'
REGISTRATION = '2ef1bf9'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_new(path, obj):
    with path.open('x') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write('\n')


def checked_spec():
    raw = (ROOT/SPEC).read_bytes()
    if raw != subprocess.check_output(['git','show',REGISTRATION+':'+SPEC], cwd=ROOT):
        raise ValueError('Changed repair registration')
    spec = json.loads(raw)
    for path, h in spec['input_sha256'].items():
        if sha(ROOT/path) != h:
            raise ValueError('Changed frozen input: '+path)
    return spec


def prepare():
    spec = checked_spec()
    # Only image composition uses the desktop's bundled Pillow; PDF extraction
    # keeps the project's frozen pypdf version.
    sys.path.append('/Users/diegozhou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages')
    from PIL import Image
    originals = {e['index']:e for e in json.loads((ROOT/'reports_v3/asr_v25/event_candidates.json').read_text())}
    catalog = {d['announcement_id']:d for d in json.loads((ROOT/'reports_v3/asr_v25/document_candidates.json').read_text())}
    PUB.mkdir(exist_ok=False); (DATA/'visual').mkdir(parents=True, exist_ok=False)
    pack, sheets = [], []
    for target in spec['events']:
        event = originals[target['index']]
        assert target['document_ids'] == event['document_ids']
        docs = []
        for ident in event['document_ids']:
            meta = catalog[ident]
            if not meta.get('source_file'):
                docs.append(dict(meta, source_available=False, pages=[], primary_terms_reviewed=False))
                continue
            path = ROOT/meta['source_file']; assert sha(path) == meta['source_sha256']
            texts = [p.extract_text() or '' for p in PdfReader(path).pages]
            assert texts == json.loads((ROOT/meta['text_file']).read_text())['pages']
            pages = []
            with pymupdf.open(path) as pdf:
                assert len(pdf) == len(texts)
                for n, text in enumerate(texts, 1):
                    dest = DATA/'visual'/(ident+'_p'+str(n)+'.png'); assert not dest.exists()
                    pdf[n-1].get_pixmap(matrix=pymupdf.Matrix(1.4,1.4), alpha=False).save(dest)
                    pages.append(dict(page=n, image_file=str(dest.relative_to(ROOT)), image_sha256=sha(dest),
                                      text=text, text_sha256=hashlib.sha256(text.encode()).hexdigest()))
            docs.append({k:meta[k] for k in ['announcement_id','title','source_role','source_file','source_sha256']} |
                        dict(source_available=True, pages=pages))
            for start in range(0, len(pages), 4):
                group = pages[start:start+4]
                images = [Image.open(ROOT/p['image_file']).convert('RGB') for p in group]
                w, h = max(im.width for im in images), max(im.height for im in images)
                canvas = Image.new('RGB', (2*w, ((len(images)+1)//2)*h), '#bbbbbb')
                for j, im in enumerate(images): canvas.paste(im, ((j%2)*w, (j//2)*h))
                dest = DATA/'visual'/(ident+'_sheet_'+str(start//4+1)+'.png'); assert not dest.exists(); canvas.save(dest)
                sheets.append(dict(index=event['index'], announcement_id=ident, image_file=str(dest.relative_to(ROOT)),
                                   image_sha256=sha(dest), pages=[p['page'] for p in group]))
        pack.append({k:event[k] for k in ['index','symbol','record_date','ex_date','source_id']} |
                    dict(documents=docs, visual_reviewed=False))
    write_new(PUB/'visual_pack.json', pack); write_new(PUB/'reading_sheets.json', sheets)
    print(dict(events=len(pack), documents=sum(len(e['documents']) for e in pack),
               pages=sum(len(d['pages']) for e in pack for d in e['documents']), sheets=len(sheets)))


if __name__ == '__main__':
    prepare()
