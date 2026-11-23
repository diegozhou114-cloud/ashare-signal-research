"""Prepare every locally cached v73 PDF not included in v72/v74 rights reading."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v76_suspension_context_scope.json'


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def run():
    spec = json.loads((ROOT / SPEC).read_bytes())
    registration = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT).decode().strip()
    for path in [SPEC, 'research/prepare_suspension_context_v76.py']:
        assert subprocess.check_output(['git', 'show', registration + ':' + path], cwd=ROOT) == (ROOT / path).read_bytes()
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    local = ROOT / spec['local_output']
    local.mkdir(parents=True, exist_ok=False)
    pages = []
    for doc in spec['documents']:
        reader = PdfReader(ROOT / doc['file'])
        assert len(reader.pages) == doc['page_count']
        subprocess.run(['pdftoppm', '-f', '1', '-l', str(doc['page_count']),
            '-scale-to', '1800', '-png', str(ROOT / doc['file']), str(local / doc['announcement_id'])],
            check=True, capture_output=True)
        for n, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ''
            text_file = local / (doc['announcement_id'] + f'_p{n}.txt')
            with text_file.open('x') as handle:
                handle.write(text)
            # pdftoppm pads the number to the document's page-count width.
            image_file = local / (doc['announcement_id'] + f'-{n:0{len(str(doc["page_count"]))}d}.png')
            assert image_file.is_file()
            text_name, image_name = str(text_file.relative_to(ROOT)), str(image_file.relative_to(ROOT))
            pages.append(dict(announcement_id=doc['announcement_id'], page=n,
                source_file=doc['file'], source_sha256=sha(doc['file']),
                text_file=text_name, text_sha256=sha(text_name),
                image_file=image_name, image_sha256=sha(image_name), visual_read_pending=True))
    manifest = dict(prepared_at=datetime.now(timezone.utc).isoformat(), protocol_sha256=sha(SPEC),
        registration_commit=registration, document_count=len(spec['documents']), page_count=len(pages),
        pages=pages, preparation_is_not_semantic_review=True, new_http_requests=0, new_market_requests=0)
    target = ROOT / spec['manifest']
    target.parent.mkdir(parents=True, exist_ok=False)
    with target.open('x') as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')
    print(json.dumps(dict(documents=len(spec['documents']), pages=len(pages))))


if __name__ == '__main__':
    run()
