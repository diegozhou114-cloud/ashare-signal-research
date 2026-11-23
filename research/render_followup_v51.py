"""Render the entire preregistered available follow-up, without altering originals."""
import hashlib
import json
from pathlib import Path
import subprocess
from PIL import Image,ImageDraw

ROOT=Path(__file__).resolve().parents[1]


def run():
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    plan=json.loads((ROOT/'research/asr_v51_followup_review_plan.json').read_text())
    for path,digest in plan['input_sha256'].items():assert sha(ROOT/path)==digest,path
    out=ROOT/'data_research/asr_v51/followup/render'
    assert not out.exists()
    out.mkdir(parents=True)
    pages,contacts=[],[]
    for document in plan['unique_documents']:
        path=ROOT/document['source_file']
        assert sha(path)==document['source_sha256']
        prefix=out/document['announcement_id']
        subprocess.run(['pdftoppm','-scale-to','1690','-png',str(path),str(prefix)],check=True,timeout=60)
        targets=sorted(out.glob(prefix.name+'-*.png'))
        assert len(targets)==document['pages']
        pages.extend(dict(announcement_id=document['announcement_id'],source_sha256=document['source_sha256'],
            page=int(p.stem.rsplit('-',1)[1]),file=str(p.relative_to(ROOT)),sha256=sha(p),visually_reviewed=False) for p in targets)
    for offset in range(0,len(pages),4):
        group=pages[offset:offset+4]
        canvas=Image.new('RGB',(2400,3480),'#dddddd');draw=ImageDraw.Draw(canvas)
        for j,row in enumerate(group):
            im=Image.open(ROOT/row['file']);im.thumbnail((1190,1690))
            x,y=j%2*1200,j//2*1740
            draw.text((x+10,y+8),f"{row['announcement_id']} page {row['page']}",fill='black');canvas.paste(im,(x,y+35))
        target=out/f'contact_{offset//4+1:02}.png';canvas.save(target)
        contacts.append(dict(file=str(target.relative_to(ROOT)),sha256=sha(target),
            pages=[dict(announcement_id=r['announcement_id'],page=r['page']) for r in group]))
    assert len(pages)==plan['unique_pages']
    with (ROOT/'reports_v3/asr_v51/followup/render_manifest.json').open('x') as f:
        json.dump(dict(pages=pages,contacts=contacts,visually_reviewed=False),f,indent=2);f.write('\n')
    print('Rendered',len(pages),'pages in',len(contacts),'contacts')


if __name__=='__main__':run()
