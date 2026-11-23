"""Prepare all eight existing primary-record blockers for one complete source review."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pymupdf
from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT / path).read_text())


def write(path, value):
    with path.open('x') as out:
        json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write('\n')


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git', 'show', 'HEAD:' + protocol], cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p, h in spec['frozen_sha256'].items():
        assert sha(p) == h, p
    output, public = ROOT / spec['data_directory'], ROOT / spec['report_directory']
    if output.exists() or public.exists():
        raise FileExistsError('Never overwrite a rights source packet')
    assert len(spec['targets']) == 8
    output.mkdir(parents=True)
    public.mkdir(parents=True)
    pages, targets = [], []
    for target in spec['targets']:
        source = ROOT / target['source_file']
        assert sha(target['source_file']) == target['source_sha256']
        pdf = PdfReader(source)
        with pymupdf.open(source) as doc:
            assert len(pdf.pages) == len(doc)
            header = ''.join(doc[0].get_text().split())[:350]
            assert target['symbol'][2:] in header
            for i, page in enumerate(doc):
                image = output / (target['announcement_id'] + '_' + str(i + 1) + '.png')
                page.get_pixmap(matrix=pymupdf.Matrix(1500 / max(page.rect.width, page.rect.height),
                                                      1500 / max(page.rect.width, page.rect.height))).save(image)
                pages.append(dict(symbol=target['symbol'], announcement_id=target['announcement_id'], page=i + 1,
                    source_file=target['source_file'], source_sha256=target['source_sha256'],
                    pypdf_text=pdf.pages[i].extract_text() or '', pymupdf_text=page.get_text(),
                    visual_file=str(image.relative_to(ROOT)), visual_sha256=sha(str(image.relative_to(ROOT))),
                    visually_reviewed_this_packet=False))
        targets.append({**target, 'pages': len(pdf.pages), 'new_facts_certified': False})
    write(output / 'full_pages.json', pages)
    write(public / 'target_readiness.json', targets)
    summary = dict(phase=spec['phase'], generated_at=datetime.now(timezone.utc).isoformat(),
        registration_commit=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        protocol_sha256=sha(protocol), target_events=8, source_pdfs=8, full_pages=len(pages),
        new_http_requests=0, new_source_facts_certified=0, new_account_replays=0, new_model_fits=0,
        unknown_components_preserved=True, new_visual_reviews=0, qualified_win_rate=None,
        whole_history_net_metrics=None, model_promoted=False,
        output_sha256={str(p.relative_to(ROOT)): sha(str(p.relative_to(ROOT)))
                       for base in (output, public) for p in base.rglob('*') if p.is_file()})
    write(public / 'summary.json', summary)
    print(json.dumps({k: v for k, v in summary.items() if k != 'output_sha256'}, ensure_ascii=False))


if __name__ == '__main__':
    run(sys.argv[1])
