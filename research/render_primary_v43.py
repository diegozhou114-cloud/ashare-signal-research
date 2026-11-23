"""Render the registered PDFs locally with two workers; never certify a review."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v43'
OUT = ROOT/'data_research/asr_v43/render'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render(doc):
    assert sha(ROOT/doc['source_file'])==doc['source_sha256']
    ident = doc['announcement_id']
    result = subprocess.run(['pdftoppm','-scale-to','1400','-png',str(ROOT/doc['source_file']),str(OUT/ident)],
                            capture_output=True,text=True,timeout=120)
    (OUT/(ident+'.log')).write_text(result.stdout+result.stderr)
    assert result.returncode==0, ident
    files = sorted(OUT.glob(ident+'-*.png'))
    assert len(files)==len(doc['pages']), ident
    return [dict(announcement_id=ident,page=int(p.stem.rsplit('-',1)[1]),file=str(p.relative_to(ROOT)),
        sha256=sha(p),source_sha256=doc['source_sha256'],visually_reviewed=False) for p in files]


def run():
    assert not (PUB/'render_manifest.json').exists()
    OUT.mkdir(parents=True,exist_ok=True)
    docs = json.loads((PUB/'documents.json').read_text())
    rows = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in as_completed([pool.submit(render,d) for d in docs]):
            result = future.result();rows += result
            print('RENDERED',result[0]['announcement_id'],'pages',len(result),flush=True)
    rows.sort(key=lambda r:(r['announcement_id'],r['page']))
    with (PUB/'render_manifest.json').open('x') as f:
        json.dump(dict(pages=rows,rendered_pages=len(rows),visually_reviewed=False),f,indent=2);f.write('\n')
    print('RENDER COMPLETE',len(rows),'pages; visual review pending',flush=True)


if __name__=='__main__':
    run()
