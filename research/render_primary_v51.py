"""Render every unique selected PDF page for literal and visual review."""
import hashlib
import json
from pathlib import Path
import subprocess

from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parents[1]


def run():
    out=ROOT/'data_research/asr_v51/render'
    out.mkdir(parents=True,exist_ok=True)
    plan=json.loads((ROOT/'research/asr_v51_source_review_plan.json').read_text())
    for path,digest in plan['input_sha256'].items():
        assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest,path
    rows=[]
    for document in plan['unique_documents']:
        source=ROOT/document['source_file']
        assert hashlib.sha256(source.read_bytes()).hexdigest()==document['source_sha256']
        prefix=out/document['announcement_id']
        assert not list(out.glob(prefix.name+'-*.png'))
        subprocess.run(['pdftoppm','-scale-to','1690','-png',str(source),str(prefix)],check=True,timeout=60)
        pages=sorted(out.glob(prefix.name+'-*.png'))
        assert len(pages)==document['pages']
        for target in pages:
            number=int(target.stem.rsplit('-',1)[1])
            rows.append(dict(announcement_id=document['announcement_id'],source_sha256=document['source_sha256'],page=number,
                file=str(target.relative_to(ROOT)),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),visually_reviewed=False))
    contacts=[]
    for offset in range(0,len(rows),4):
        group=rows[offset:offset+4]
        canvas=Image.new('RGB',(2400,3480),'#dddddd')
        draw=ImageDraw.Draw(canvas)
        for j,row in enumerate(group):
            im=Image.open(ROOT/row['file'])
            im.thumbnail((1190,1690))
            x,y=(j%2)*1200,(j//2)*1740
            draw.text((x+10,y+8),f"{row['announcement_id']} page {row['page']}",fill='black')
            canvas.paste(im,(x,y+35))
        target=out/f'contact_{offset//4+1:02}.png'
        canvas.save(target)
        contacts.append(dict(file=str(target.relative_to(ROOT)),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
            pages=[dict(announcement_id=r['announcement_id'],page=r['page']) for r in group]))
    assert len(rows)==plan['unique_pages']
    with (ROOT/'reports_v3/asr_v51/render_manifest.json').open('x') as handle:
        json.dump(dict(pages=rows,contacts=contacts,visually_reviewed=False),handle,indent=2);handle.write('\n')
    print(f'Rendered {len(rows)} pages into {len(contacts)} contact sheets')


if __name__=='__main__':
    run()
