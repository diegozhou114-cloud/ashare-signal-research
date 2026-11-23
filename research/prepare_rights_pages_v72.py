"""Extract and render all preregistered local issuer pages without network access."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pymupdf

ROOT=Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def run(protocol):
    spec=json.loads((ROOT/protocol).read_text())
    commit=subprocess.check_output(['git','log','-1','--format=%H','--',protocol],cwd=ROOT,text=True).strip()
    assert commit and subprocess.check_output(['git','show',commit+':'+protocol],cwd=ROOT)==(ROOT/protocol).read_bytes()
    for path,digest in spec['input_sha256'].items():assert sha(path)==digest,path
    out=ROOT/spec['local_output'];out.mkdir(parents=True,exist_ok=False)
    pages=[]
    for source in spec['documents']:
        assert sha(source['file'])==source['sha256']
        document=pymupdf.open(ROOT/source['file'])
        for i,page in enumerate(document):
            prefix=out/(source['announcement_id']+'_p'+str(i+1))
            text=Path(str(prefix)+'.txt');image=Path(str(prefix)+'.png')
            with text.open('x')as handle:handle.write(page.get_text())
            page.get_pixmap(matrix=pymupdf.Matrix(1.25,1.25)).save(image)
            pages.append(dict(announcement_id=source['announcement_id'],symbol=source['symbol'],source_file=source['file'],
                source_sha256=source['sha256'],page=i+1,document_pages=len(document),
                text_file=str(text.relative_to(ROOT)),text_sha256=sha(text),
                image_file=str(image.relative_to(ROOT)),image_sha256=sha(image)))
    manifest=dict(status='ALL_REGISTERED_PAGES_EXTRACTED_AND_RENDERED_VISUAL_REVIEW_PENDING',registration_commit=commit,
        prepared_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),documents=len(spec['documents']),
        total_pages=len(pages),extraction='PyMuPDF page.get_text()',rendering='PyMuPDF Matrix(1.25,1.25)',
        pages=pages,new_http_requests=0,new_market_requests=0,new_fills=0)
    public=ROOT/spec['page_manifest'];public.parent.mkdir(parents=True,exist_ok=True)
    with public.open('x')as handle:json.dump(manifest,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print(json.dumps(dict(documents=len(spec['documents']),pages=len(pages),manifest=spec['page_manifest']),ensure_ascii=False))


if __name__=='__main__':run(sys.argv[1])
