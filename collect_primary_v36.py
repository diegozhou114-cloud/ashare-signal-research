"""Use the frozen paginated CNINFO transport in an isolated v36 namespace."""
from collections import Counter
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader

import collect_primary_repair_v34 as transport

ROOT = Path(__file__).resolve().parent
PUB = ROOT/'reports_v3/asr_v36'
DATA = ROOT/'data_research/asr_v36'
SPEC = 'research/asr_v36_first_interruptions.json'
REGISTRATION = '77ccbb5'
AMENDMENT = 'research/asr_v36_pagination_amendment.json'
AMENDMENT_COMMIT = '76b2f68'


def collect():
    raw = (ROOT/SPEC).read_bytes()
    assert raw == subprocess.check_output(['git', 'show', REGISTRATION+':'+SPEC], cwd=ROOT)
    spec = json.loads(raw)
    for path, expected in spec['input_sha256'].items():
        assert transport.sha(ROOT/path) == expected, path
    amendment_raw = (ROOT/AMENDMENT).read_bytes()
    assert amendment_raw == subprocess.check_output(['git', 'show', AMENDMENT_COMMIT+':'+AMENDMENT], cwd=ROOT)
    amendment = json.loads(amendment_raw)
    for path, expected in amendment['initial_files_sha256'].items():
        assert transport.sha(ROOT/path) == expected, path
    spec['collection'].update(amendment['collection_overrides'])
    # Only the transport class is reused. Its old collection entry point is
    # never called; every response/checkpoint is explicitly redirected to v36.
    transport.PUB, transport.DATA = PUB, DATA
    collector = transport.Collector(spec)
    orgs = {r['code']: r['orgId'] for r in json.loads((ROOT/spec['collection']['stock_map_file']).read_text())['stockList']}
    directories, selected = [], {}
    for e in spec['events']:
        try:
            d = collector.directory(e, orgs[e['symbol'][2:]])
            for row in d['announcements']:
                title = row['title']
                if any(s in title for s in spec['collection']['issuer_subjects']) and any(a in title for a in spec['collection']['issuer_actions']):
                    selected[row['announcement_id']] = dict(row, event_index=e['index'])
        except (AssertionError, ValueError, KeyError, TypeError) as exc:
            d = dict(index=e['index'], symbol=e['symbol'], complete=False, error=repr(exc))
        directories.append(d)
        transport.save(PUB/'directories.json', directories)
        print('DIRECTORY', e['symbol'], d['complete'], len(selected), flush=True)
    docs = []
    for row in sorted(selected.values(), key=lambda r: (r['published_date'], r['announcement_id'])):
        d = dict(row, source_reviewed=False)
        try:
            path = collector.request('pdf_'+row['announcement_id'], 'GET', row['url'])
            if not path.read_bytes().startswith(b'%PDF'):
                raise ValueError('HTTP response is not a PDF')
            pages = [dict(page=i+1, text=p.extract_text() or '') for i, p in enumerate(PdfReader(path).pages)]
            assert pages
            d.update(source_file=str(path.relative_to(ROOT)), source_sha256=transport.sha(path),
                     pages=pages, source_available=True)
        except (AssertionError, ValueError, KeyError, TypeError) as exc:
            d.update(source_available=False, error=repr(exc))
        docs.append(d)
        transport.save(PUB/'documents.json', docs)
        print('DOCUMENT', row['announcement_id'], d['source_available'], flush=True)
    summary = dict(registration_commit=REGISTRATION, complete_directories=sum(d['complete'] for d in directories),
        expected_directories=3, documents=len(docs), available_documents=sum(d['source_available'] for d in docs),
        network_requests=len(collector.records), status_counts=dict(Counter(str(r.get('status_code', r['state'])) for r in collector.records)),
        source_reviewed=False, qualified_win_rate=None)
    transport.save(PUB/'collection_summary.json', summary)
    print(json.dumps(summary), flush=True)


if __name__ == '__main__':
    collect()
