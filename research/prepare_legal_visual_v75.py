"""Render the fixed remaining legal-opinion pages using local bytes only."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v75_full_legal_visual_scope.json'


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def run():
    spec = json.loads((ROOT / SPEC).read_bytes())
    registration = subprocess.check_output(
        ['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT
    ).decode().strip()
    for path in [SPEC, 'research/prepare_legal_visual_v75.py']:
        assert subprocess.check_output(['git', 'show', registration + ':' + path], cwd=ROOT) == (ROOT / path).read_bytes()
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    previous = json.loads((ROOT / spec['previous_manifest']).read_bytes())
    document = next(d for d in previous['documents'] if d['announcement_id'] == spec['announcement_id'])
    assert document['pages'] == 31
    output = ROOT / spec['local_output']
    output.mkdir(parents=True, exist_ok=False)
    subprocess.run([
        'pdftoppm', '-f', '2', '-l', '31', '-scale-to', '1800', '-png',
        str(ROOT / document['file']), str(output / 'legal')
    ], check=True, capture_output=True)
    pages = []
    for previous_page in document['pages_manifest']:
        n = previous_page['page']
        assert sha(previous_page['text_file']) == previous_page['text_sha256']
        image = previous_page['image_file'] if n == 1 else str((output / f'legal-{n:02}.png').relative_to(ROOT))
        assert (ROOT / image).is_file(), image
        if n == 1:
            assert sha(image) == previous_page['image_sha256']
        pages.append(dict(page=n, text_file=previous_page['text_file'],
            text_sha256=previous_page['text_sha256'], image_file=image,
            image_sha256=sha(image), prior_v74_visual_review=n == 1,
            v75_semantically_reviewed=False))
    manifest = dict(prepared_at=datetime.now(timezone.utc).isoformat(),
        protocol_sha256=sha(SPEC), registration_commit=registration,
        announcement_id=spec['announcement_id'], source_file=document['file'],
        source_sha256=sha(document['file']), pages=pages, new_pages_rendered=30,
        reused_cover_images=1, rendering_is_not_semantic_review=True,
        new_http_requests=0, new_market_requests=0)
    dest = ROOT / spec['manifest']
    dest.parent.mkdir(parents=True, exist_ok=False)
    with dest.open('x') as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write('\n')
    print(json.dumps(dict(pages=len(pages), new_pages_rendered=30, reused_cover_images=1)))


if __name__ == '__main__':
    run()
