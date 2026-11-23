"""Extract all local candidate PDF pages and render predetermined rights contexts."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess

from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[1]
SPEC='research/asr_v74_local_rights_context.json'


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def save(path,value):
    with path.open('x') as handle:
        json.dump(value,handle,ensure_ascii=False,indent=2,allow_nan=False);handle.write('\n')


def run():
    spec=json.loads((ROOT/SPEC).read_text())
    for path,digest in spec['input_sha256'].items():
        assert sha(path)==digest,path
    local=ROOT/spec['local_output'];local.mkdir(parents=True,exist_ok=False)
    documents=[]
    for document in spec['documents']:
        reader=PdfReader(ROOT/document['file'])
        assert len(reader.pages)==document['pages']
        texts=[p.extract_text() or '' for p in reader.pages]
        hits={i for i,text in enumerate(texts,1) if re.search(spec['page_pattern'],re.sub(r'\s+','',text))}
        selected={1}
        for i in hits:
            selected.update(range(max(1,i-spec['context_pages_each_side']),min(len(texts),i+spec['context_pages_each_side'])+1))
        all_pages=[]
        for i,text in enumerate(texts,1):
            text_path=local/(document['announcement_id']+'_p'+str(i)+'.txt')
            with text_path.open('x') as handle:handle.write(text)
            item=dict(page=i,text_file=str(text_path.relative_to(ROOT)),text_sha256=sha(text_path),
                extracted_characters=len(text),pattern_hit=i in hits,selected_for_visual_review=i in selected)
            if i in selected:
                stem=local/(document['announcement_id']+'_p'+str(i))
                result=subprocess.run(['pdftoppm','-f',str(i),'-l',str(i),'-scale-to',str(spec['render_scale_to']),
                    '-png','-singlefile',str(ROOT/document['file']),str(stem)],capture_output=True,text=True)
                assert result.returncode==0,result.stderr
                image=stem.with_suffix('.png')
                item.update(image_file=str(image.relative_to(ROOT)),image_sha256=sha(image))
            all_pages.append(item)
        documents.append(dict(document,pages_manifest=all_pages))
        print(document['announcement_id'],'extracted',len(texts),'pattern hits',len(hits),'rendered',len(selected),flush=True)
    manifest=dict(phase=spec['phase'],prepared_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(SPEC),documents=documents,
        text_extraction_is_not_semantic_review=True,new_event_terms_verified=0,
        new_http_requests=0,new_market_requests=0,new_fills=0,new_account_replays=0,qualified_win_rate=None)
    save(ROOT/spec['manifest'],manifest)


if __name__=='__main__':
    run()
