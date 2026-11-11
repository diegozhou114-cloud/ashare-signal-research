"""Render every page of the registered unknown-cash source batch; never approve terms."""
import hashlib
import json
from pathlib import Path
import subprocess

import pymupdf
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parent
REGISTRATION = '8b16caf'
SPEC = 'research/asr_v26_term_review.json'
PUB = ROOT/'reports_v3/asr_v26'
DATA = ROOT/'data_research/asr_v26'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def checked_spec():
    original = subprocess.check_output(['git','show',REGISTRATION+':'+SPEC],cwd=ROOT)
    if (ROOT/SPEC).read_bytes() != original:
        raise ValueError('Changed v26 registration')
    spec = json.loads(original)
    for p,digest in spec['frozen_sha256'].items():
        if sha(ROOT/p) != digest:
            raise ValueError('Changed frozen input: '+p)
    return spec


def prepare():
    spec = checked_spec()
    events = json.loads((ROOT/spec['event_file']).read_text())
    docs = {d['announcement_id']:d for d in json.loads((ROOT/spec['document_file']).read_text())}
    if (PUB/'stage1_visual_pack.json').exists():
        raise ValueError('Do not overwrite completed visual pack')
    PUB.mkdir(exist_ok=True)
    (DATA/'visual').mkdir(parents=True,exist_ok=True)
    pack = []
    for e in events:
        if e['index'] not in spec['stage1_event_indices']:
            continue
        references = []
        for identity in e['document_ids']:
            d = docs[identity]
            if sha(ROOT/d['source_file']) != d['source_sha256']:
                raise ValueError('Changed PDF')
            saved = json.loads((ROOT/d['text_file']).read_text())
            extracted = [p.extract_text() or '' for p in PdfReader(ROOT/d['source_file']).pages]
            if extracted != saved['pages']:
                raise ValueError('Changed pypdf extraction')
            with pymupdf.open(ROOT/d['source_file']) as pdf:
                pages = []
                for n,page in enumerate(pdf,1):
                    text = extracted[n-1]
                    path = DATA/'visual'/(identity+'_p'+str(n)+'.png')
                    if path.exists():
                        raise ValueError('Do not overwrite render')
                    page.get_pixmap(matrix=pymupdf.Matrix(1.4,1.4),alpha=False).save(path)
                    pages.append(dict(page=n,image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),
                                      text=text,text_sha256=hashlib.sha256(text.encode()).hexdigest()))
            references.append(dict(announcement_id=identity,title=d['title'],source_role=d['source_role'],
                source_file=d['source_file'],source_sha256=d['source_sha256'],pages=pages))
        pack.append(dict(index=e['index'],symbol=e['symbol'],record_date=e['record_date'],ex_date=e['ex_date'],
                         source_id=e['source_id'],documents=references,visual_reviewed=False))
    path = PUB/'stage1_visual_pack.json'
    path.write_text(json.dumps(pack,ensure_ascii=False,indent=2)+'\n')
    print(dict(events=len(pack),documents=sum(len(e['documents']) for e in pack),
               pages=sum(len(d['pages']) for e in pack for d in e['documents'])))


if __name__ == '__main__':
    prepare()
