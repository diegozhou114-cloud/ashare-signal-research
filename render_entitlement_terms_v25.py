"""Full relevant pages for every ambiguous term event; never approve a field."""
import json
import pymupdf
from PIL import Image

from asr_reference_ingest import ROOT,dump,sha
from asr_entitlement_terms_v25 import checked_spec,PUB


def render():
    checked_spec();directory=ROOT/'data_research/asr_v25/visual';directory.mkdir(parents=True,exist_ok=True)
    events=json.loads((PUB/'event_candidates.json').read_text())
    docs={d['announcement_id']:d for d in json.loads((PUB/'document_candidates.json').read_text())}
    pack=[]
    for e in events:
        if not e['conflicting_fields']:continue
        d=docs[e['source_id']];quotes=[dict(q,field=f) for f in e['conflicting_fields'] for q in d['candidates'][f] if q['eligible_candidate']]
        pages=sorted({1}|{q['page'] for q in quotes});pdf=pymupdf.open(ROOT/d['source_file']);images=[];refs=[]
        for n in pages:
            path=directory/(e['source_id']+'_p'+str(n)+'.png')
            pdf[n-1].get_pixmap(matrix=pymupdf.Matrix(1.2,1.2),alpha=False).save(path)
            images.append(Image.open(path).convert('RGB'));refs.append(dict(page=n,file=str(path.relative_to(ROOT)),sha256=sha(path)))
        image=Image.new('RGB',(max(i.width for i in images),sum(i.height for i in images)),'white');y=0
        for i in images:image.paste(i,(0,y));y+=i.height
        path=directory/('event_'+str(e['index'])+'.png');image.save(path)
        pack.append(dict(index=e['index'],symbol=e['symbol'],ex_date=e['ex_date'],source_id=e['source_id'],
            source_file=d['source_file'],source_sha256=d['source_sha256'],pages=refs,quotes=quotes,
            image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),visual_reviewed=False))
    dump(PUB/'conflict_visual_pack.json',pack);print(dict(events=len(pack),full_pages=sum(len(p['pages']) for p in pack)))


if __name__=='__main__':render()
