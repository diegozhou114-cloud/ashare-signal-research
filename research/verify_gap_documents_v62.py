"""Audit all frozen source identities and document bytes; never certify semantics."""
from collections import Counter, defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import warnings

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = 'research/asr_v62_audit_contract.json'
TERM = re.compile('停牌|复牌|恢复交易|退市风险警示|终止上市')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def csv_rows(path):
    with (ROOT/path).open() as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields=None):
    with Path(path).open('x', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fields or list(rows[0]), lineterminator='\n')
        writer.writeheader(); writer.writerows(rows)


def ordered_receipts(directory):
    rows = [json.loads(p.read_text()) for p in Path(directory).glob('http*.json')]
    check(all(type(r['index']) is int for r in rows), 'Invalid transport receipt index')
    rows.sort(key=lambda r: r['index'])
    check([r['index'] for r in rows] == list(range(len(rows))), 'Missing or duplicate transport receipt')
    return rows


def audit():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', CONTRACT], cwd=ROOT, text=True).strip()
    check(commit, 'Audit is not committed')
    for path in (CONTRACT, 'research/verify_gap_documents_v62.py'):
        check((ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT), 'Audit changed after freeze')
    contract = read(CONTRACT)
    for path, digest in contract['sha256'].items():
        check(sha(ROOT/path) == digest, 'Registered source changed')
    spec = read('research/asr_v62_source_documents.json')
    cache = read(spec['cache_manifest'])['exact_url_cache']
    prior = subprocess.check_output(['git', 'ls-tree', '-r', '--name-only', spec['preserve_base_commit']], cwd=ROOT, text=True).splitlines()
    changed = subprocess.check_output(['git', 'diff', spec['preserve_base_commit'], '--name-only'], cwd=ROOT, text=True).splitlines()
    check(not set(prior).intersection(changed), 'Prior tracked evidence/model/result changed')
    pub = Path(spec['output']); data = Path(spec['data_output'])
    source_commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(pub/'document_manifest.json')], cwd=ROOT, text=True).strip()
    check(source_commit, 'Acquisition results not sealed')
    for name in ('document_manifest.json', 'documents.csv', 'collection_summary.json'):
        path = str(pub/name)
        check((ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', source_commit+':'+path], cwd=ROOT), 'Acquisition result changed')
    tasks = sorted(csv_rows(spec['candidate_queue']), key=lambda r: (r['published_date'], r['symbol'], r['announcement_id']))
    manifest = read(str(pub/'document_manifest.json'))
    summary = read(str(pub/'collection_summary.json'))
    flattened = csv_rows(str(pub/'documents.csv'))
    check(len(tasks) == len(manifest) == len(flattened) == spec['expected_documents'] == 1734, 'Full source denominator changed')
    responses = ordered_receipts(ROOT/data/'http')
    check(len(responses) == summary['requests'] <= spec['maximum_network_requests'], 'Network budget/count changed')
    transport = {r['file']: r for r in responses if r.get('file')}
    for r in responses:
        check(r['method'] == 'GET' and r['url'] in {t['url'] for t in tasks}, 'Unregistered network source')
        if r.get('file'):
            check(sha(ROOT/r['file']) == r['sha256'], 'Raw HTTP payload changed')
    check(len({r['url'] for r in responses}) == len(responses), 'Repeated URL request')
    counts, parser, references, network_sources = Counter(), [], [], set()
    pages_checked, characters, candidate_pages, empty_pages = 0, 0, 0, 0
    for index, (task, entry, flat) in enumerate(zip(tasks, manifest, flattened)):
        check(entry['index'] == index and entry['url'] == task['url'], 'Source order/identity changed')
        check(sha(ROOT/entry['file']) == entry['sha256'], 'Document checkpoint changed')
        record = read(entry['file'])
        check(all(record[k] == task[k] for k in task), 'Original candidate association changed')
        check(record['semantic_reviewed'] is False and record['visual_reviewed'] is False, 'Extraction falsely certifies review')
        check(record['source_status'] == entry['source_status'] == flat['source_status'], 'Source status mismatch')
        counts[record['source_status']] += 1
        if record.get('source_file'):
            check(sha(ROOT/record['source_file']) == record['source_sha256'], 'Primary document changed')
            if record['source_kind'] == 'EXACT_URL_FROZEN_CACHE':
                check(task['url'] in cache and record['source_file'] == cache[task['url']]['file'] and
                      record['source_sha256'] == cache[task['url']]['sha256'], 'Cache URL/hash mismatch')
            else:
                receipt = transport[record['source_file']]
                check(receipt['url'] == task['url'] and receipt['sha256'] == record['source_sha256'], 'Primary response association mismatch')
                network_sources.add(record['source_file'])
        if record['source_status'] == 'PDF_TEXT_EXTRACTED_NOT_REVIEWED':
            check((ROOT/record['source_file']).read_bytes().startswith(b'%PDF-'), 'Non-PDF response treated as PDF')
            check(sha(ROOT/record['pages_file']) == record['pages_sha256'], 'Page text changed')
            pages = read(record['pages_file'])
            check(len(pages) == record['pages'] and [p['page'] for p in pages] == list(range(1, len(pages)+1)), 'Page denominator/order changed')
            chars = sum(len(p['text']) for p in pages)
            check(chars == record['extracted_characters'], 'Extracted character count mismatch')
            state_pages = []
            for page in pages:
                hits = [(m.start(), m.end()) for m in TERM.finditer(page['text'])]
                if hits:
                    state_pages.append(dict(page=page['page'], occurrence_count=len(hits),
                                            spans=[dict(start=a, end=b) for a, b in hits]))
                    references.append(dict(symbol=task['symbol'], announcement_id=task['announcement_id'],
                         published_date=task['published_date'], title=task['title'],
                         associated_exact_dates=task['associated_exact_dates'], page=page['page'],
                         source_file=record['source_file'], source_sha256=record['source_sha256'],
                         pages_file=record['pages_file'], pages_sha256=record['pages_sha256'],
                         occurrences=len(hits), semantic_reviewed=False))
                empty_pages += not page['text'].strip()
            check(state_pages == record['pages_with_state_terms'], 'Term offsets/pages changed')
            check(len(state_pages) == int(flat['pages_with_state_terms']), 'Flat page coverage mismatch')
            pages_checked += len(pages); characters += chars; candidate_pages += len(state_pages)
            # A different parser checks the page tree for every acquired PDF; it does not certify text meaning.
            try:
                with warnings.catch_warnings(record=True):
                    other = PdfReader(ROOT/record['source_file'])
                    n = len(other.pages)
                state = 'PAGE_COUNT_MATCH' if n == len(pages) else 'PAGE_COUNT_DISAGREEMENT'
                parser.append(dict(symbol=task['symbol'], announcement_id=task['announcement_id'],
                                   extraction_pages=len(pages), independent_pages=n, status=state, error=''))
            except Exception as exc:
                parser.append(dict(symbol=task['symbol'], announcement_id=task['announcement_id'], extraction_pages=len(pages),
                                   independent_pages='', status='INDEPENDENT_PARSER_FAILED', error=type(exc).__name__+': '+str(exc)[:350]))
    check(dict(counts) == summary['source_status_counts'], 'Summary source statuses changed')
    check(pages_checked == summary['extracted_pages'] and characters == summary['extracted_characters'], 'All-page total mismatch')
    successful_gets = {r['file'] for r in responses if r.get('error') is None}
    check(network_sources == successful_gets, 'Successful response lost or unregistered PDF introduced')
    remaining = csv_rows('reports_v3/asr_v61/remaining_exact_dates.csv')
    by_date = defaultdict(set)
    for task, entry in zip(tasks, manifest):
        if entry['source_status'] == 'PDF_TEXT_EXTRACTED_NOT_REVIEWED':
            for day in task['associated_exact_dates'].split('|'):
                by_date[(task['symbol'], day)].add(task['announcement_id'])
    task_coverage = [dict(symbol=r['symbol'], exact_date=r['exact_date'],
                          candidate_documents_acquired=len(by_date[(r['symbol'], r['exact_date'])]),
                          exact_date_state_verified=False) for r in remaining]
    write_csv(ROOT/pub/'candidate_state_pages.csv', references,
              fields=['symbol','announcement_id','published_date','title','associated_exact_dates','page','source_file','source_sha256','pages_file','pages_sha256','occurrences','semantic_reviewed'])
    write_csv(ROOT/pub/'independent_pdf_page_counts.csv', parser,
              fields=['symbol','announcement_id','extraction_pages','independent_pages','status','error'])
    write_csv(ROOT/pub/'unresolved_date_source_coverage.csv', task_coverage)
    result = dict(status='PASS_SOURCE_INTEGRITY_ONLY', audit_commit=commit, source_result_commit=source_commit,
                  frozen_source_tasks=len(tasks), preserved_prior_tracked_files=len(prior),
                  source_status_counts=dict(counts), requests=len(responses), extracted_pages=pages_checked,
                  extracted_characters=characters, blank_extracted_pages=empty_pages,
                  candidate_state_pages=candidate_pages, parser_status_counts=dict(Counter(r['status'] for r in parser)),
                  original_unresolved_exact_dates=len(task_coverage),
                  exact_dates_with_acquired_candidate_documents=sum(r['candidate_documents_acquired']>0 for r in task_coverage),
                  newly_semantically_reviewed_documents=0, newly_verified_exact_dates=0,
                  new_prices=0, new_fills=0, qualified_win_rate=None, whole_history_net_metrics=None)
    with (ROOT/pub/'verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    audit()
