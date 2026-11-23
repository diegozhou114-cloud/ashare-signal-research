"""Fetch the eight preregistered annual/adoption sources for all four barriers."""
import json
import subprocess

from pypdf import PdfReader

import collect_primary_repair_v34 as transport

ROOT = transport.ROOT
PUB = ROOT/'reports_v3/asr_v45/supplement'
DATA = ROOT/'data_research/asr_v45/supplement'


def collect():
    name = 'research/asr_v45_settlement_supplement.json'
    raw = (ROOT/name).read_bytes()
    commit = subprocess.check_output(['git','log','-1','--format=%H','--',name],cwd=ROOT,text=True).strip()
    assert raw == subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
    spec = json.loads(raw)
    for name, expected in spec['input_sha256'].items():
        assert transport.sha(ROOT/name) == expected, name
    PUB.mkdir(parents=True, exist_ok=True)
    assert not (PUB/'collection_summary.json').exists()
    transport.PUB, transport.DATA = PUB, DATA
    collector = transport.Collector(spec)
    docs = []
    for row in spec['documents']:
        d = dict(row)
        try:
            path = collector.request('pdf_'+row['announcement_id'], 'GET', row['url'])
            assert path.read_bytes().startswith(b'%PDF')
            d.update(source_file=str(path.relative_to(ROOT)), source_sha256=transport.sha(path),
                source_available=True, source_reviewed=False,
                pages=[dict(page=i+1, text=p.extract_text() or '') for i, p in enumerate(PdfReader(path).pages)])
        except (AssertionError, ValueError) as exc:
            d.update(source_available=False, error=repr(exc))
        docs.append(d)
        transport.save(PUB/'documents.json', docs)
        print('DOCUMENT', row['announcement_id'], d['source_available'], len(d.get('pages', [])), flush=True)
    transport.save(PUB/'collection_summary.json', dict(documents=len(docs),
        available_documents=sum(d['source_available'] for d in docs), network_requests=len(collector.records),
        source_reviewed=False, qualified_win_rate=None))


if __name__ == '__main__':
    collect()
