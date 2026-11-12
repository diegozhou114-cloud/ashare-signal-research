"""Registered, bounded supplementary documents and public-rule discovery."""
import json
import subprocess
from urllib.parse import urlencode

from bs4 import BeautifulSoup
from pypdf import PdfReader

import collect_primary_repair_v34 as transport

ROOT = transport.ROOT
PUB = ROOT/'reports_v3/asr_v37/supplement'
DATA = ROOT/'data_research/asr_v37/supplement'


def collect():
    path = 'research/asr_v37_settlement_supplement.json'
    raw = (ROOT/path).read_bytes()
    assert raw == subprocess.check_output(['git', 'show', 'fbdf153:'+path], cwd=ROOT)
    spec = json.loads(raw)
    for p, h in spec['input_sha256'].items():
        assert transport.sha(ROOT/p) == h
    transport.PUB, transport.DATA = PUB, DATA
    collector = transport.Collector(spec)
    docs = []
    for row in spec['documents']:
        d = dict(row)
        try:
            p = collector.request('pdf_'+row['announcement_id'], 'GET', row['url'])
            assert p.read_bytes().startswith(b'%PDF')
            d.update(source_file=str(p.relative_to(ROOT)), source_sha256=transport.sha(p), source_available=True,
                pages=[dict(page=i+1, text=p.extract_text() or '') for i, p in enumerate(PdfReader(p).pages)])
        except (AssertionError, ValueError) as exc:
            d.update(source_available=False, error=repr(exc))
        docs.append(d)
        transport.save(PUB/'documents.json', docs)
        print('DOCUMENT', row['announcement_id'], d['source_available'], len(d.get('pages', [])), flush=True)
    searches = []
    for i, query in enumerate(spec['queries']):
        try:
            p = collector.request('search_'+str(i), 'GET', 'https://html.duckduckgo.com/html/?'+urlencode(dict(q=query)))
            soup = BeautifulSoup(p.read_bytes(), 'html.parser')
            results = [dict(title=a.get_text(' ', strip=True), href=a.get('href')) for a in soup.select('.result__a')]
            searches.append(dict(query=query, source_file=str(p.relative_to(ROOT)), results=results,
                text=soup.get_text(' ', strip=True)))
            print('SEARCH', query, len(results), flush=True)
        except ValueError as exc:
            searches.append(dict(query=query, error=repr(exc)))
        transport.save(PUB/'searches.json', searches)


if __name__ == '__main__':
    collect()
