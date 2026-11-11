"""Two-column full-page reading sheets; preserve every page, including ancillary sources."""
import sys
sys.path.append('/Users/diegozhou/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages')
from PIL import Image
from prepare_term_review_v26 import ROOT,PUB,DATA,checked_spec,sha
import json


def assemble():
    checked_spec()
    target=PUB/'stage1_reading_sheets.json'
    if target.exists():raise ValueError('Do not overwrite completed sheets')
    sheets=[]
    for e in json.loads((PUB/'stage1_visual_pack.json').read_text()):
        refs=[dict(p,announcement_id=d['announcement_id']) for d in e['documents'] for p in d['pages']]
        for start in range(0,len(refs),4):
            group=refs[start:start+4]
            images=[Image.open(ROOT/p['image_file']).convert('RGB') for p in group]
            w=max(i.width for i in images);h=max(i.height for i in images)
            canvas=Image.new('RGB',(2*w,((len(images)+1)//2)*h),'#bbbbbb')
            for n,im in enumerate(images):canvas.paste(im,((n%2)*w,(n//2)*h))
            path=DATA/'visual'/('event_'+str(e['index'])+'_sheet_'+str(start//4+1)+'.png')
            if path.exists():raise ValueError('Do not overwrite sheet')
            canvas.save(path)
            sheets.append(dict(index=e['index'],image_file=str(path.relative_to(ROOT)),image_sha256=sha(path),
                               pages=[{k:p[k] for k in ['announcement_id','page','image_file','image_sha256']} for p in group]))
    target.write_text(json.dumps(sheets,ensure_ascii=False,indent=2)+'\n')
    print({'sheets':len(sheets),'pages':sum(len(s['pages']) for s in sheets)})


if __name__=='__main__':assemble()
