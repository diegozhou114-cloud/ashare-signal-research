"""Render every mechanically selected source page and preserve the raw manifest."""
import hashlib
from itertools import groupby
import json
from pathlib import Path
import subprocess
from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parents[1]


def run():
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    plan=json.loads((ROOT/'research/asr_v52_source_review_plan.json').read_text())
    for path,digest in plan['input_sha256'].items():assert sha(ROOT/path)==digest,path
    out=ROOT/'data_research/asr_v52/render';assert not out.exists();out.mkdir(parents=True)
    pages,contacts=[],[]
    for d in plan['unique_documents']:
        source=ROOT/d['source_file'];assert sha(source)==d['source_sha256']
        prefix=out/d['announcement_id']
        for _,group in groupby(enumerate(d['review_pages']),lambda row:row[1]-row[0]):
            numbers=[p for _,p in group]
            subprocess.run(['pdftoppm','-f',str(numbers[0]),'-l',str(numbers[-1]),'-scale-to','1690','-png',str(source),str(prefix)],check=True,timeout=60)
        files=sorted(out.glob(prefix.name+'-*.png'))
        assert {int(p.stem.rsplit('-',1)[1]) for p in files}==set(d['review_pages'])
        pages.extend(dict(announcement_id=d['announcement_id'],source_sha256=d['source_sha256'],
            page=int(p.stem.rsplit('-',1)[1]),file=str(p.relative_to(ROOT)),sha256=sha(p),visually_reviewed=False) for p in files)
    for offset in range(0,len(pages),4):
        group=pages[offset:offset+4];canvas=Image.new('RGB',(2400,3480),'#dddddd');draw=ImageDraw.Draw(canvas)
        for j,row in enumerate(group):
            im=Image.open(ROOT/row['file']);im.thumbnail((1190,1690));x,y=j%2*1200,j//2*1740
            draw.text((x+10,y+8),f"{row['announcement_id']} page {row['page']}",fill='black');canvas.paste(im,(x,y+35))
        path=out/f'contact_{offset//4+1:02}.png';canvas.save(path)
        contacts.append(dict(file=str(path.relative_to(ROOT)),sha256=sha(path),
            pages=[dict(announcement_id=r['announcement_id'],page=r['page']) for r in group]))
    assert len(pages)==plan['selected_review_pages']
    with (ROOT/'reports_v3/asr_v52/render_manifest.json').open('x') as f:
        json.dump(dict(pages=pages,contacts=contacts,visually_reviewed=False),f,indent=2);f.write('\n')
    print('Rendered',len(pages),'selected pages in',len(contacts),'contacts')


if __name__=='__main__':run()
