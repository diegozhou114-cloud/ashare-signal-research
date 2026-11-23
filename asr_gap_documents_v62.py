"""Fetch the complete frozen source-document queue; extraction is not review."""
from collections import Counter
import csv
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import subprocess

import pymupdf

import asr_gap_sources_v60 as g

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v62_source_documents.json'


def ordered_documents(rows):
    keys = [(r['symbol'], r['announcement_id']) for r in rows]
    g.check(len(keys) == len(set(keys)) and len({r['url'] for r in rows}) == len(rows), 'Duplicate source task')
    for row in rows:
        g.check(row['full_directory'] == 'True', 'Candidate came from an incomplete directory')
        g.check(row['url'].startswith('https://static.cninfo.com.cn/finalpage/'), 'Unapproved primary document URL')
    return sorted(rows, key=lambda r: (r['published_date'], r['symbol'], r['announcement_id']))


def source_pages(path):
    g.check(Path(path).read_bytes().startswith(b'%PDF-'), 'Not a PDF response')
    with pymupdf.open(path) as pdf:
        g.check(not pdf.needs_pass, 'Password-protected PDF: no decryption attempted')
        g.check(pdf.page_count > 0, 'Empty PDF')
        return [dict(page=i+1, text=page.get_text('text')) for i, page in enumerate(pdf)]


def passage_candidates(pages):
    """Lossless page references for later review, never effective-date inference."""
    records = []
    for page in pages:
        text = page['text']
        hits = list(re.finditer('停牌|复牌|恢复交易|退市风险警示|终止上市', text))
        if hits:
            records.append(dict(page=page['page'], occurrence_count=len(hits),
                                spans=[dict(start=m.start(), end=m.end()) for m in hits]))
    return records


def checked_spec():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    g.check(commit, 'Uncommitted source protocol')
    for path in (SPEC, 'asr_gap_documents_v62.py', 'test_gap_documents_v62.py'):
        g.check((ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT), 'Changed registered implementation')
    spec = json.loads((ROOT/SPEC).read_text())
    for path, digest in spec['input_sha256'].items():
        g.check(g.sha(ROOT/path) == digest, 'Changed source input: '+path)
    cache = json.loads((ROOT/spec['cache_manifest']).read_text())
    for path, digest in cache['catalog_sha256'].items():
        g.check(g.sha(ROOT/path) == digest, 'Changed cache provenance catalog')
    for row in cache['exact_url_cache'].values():
        g.check(g.sha(ROOT/row['file']) == row['sha256'], 'Changed cached PDF')
    g.check(not cache['conflicting_cached_payload_urls'], 'Conflicting cached PDF requires explicit review')
    return spec, cache, commit


def collect():
    spec, cache, commit = checked_spec()
    public, data = ROOT/spec['output'], ROOT/spec['data_output']
    public.mkdir(exist_ok=False); data.mkdir(parents=True, exist_ok=False)
    lock = (data/'run.lock').open('x'); fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    raw, parsed, records = data/'http', data/'pages', data/'documents'
    raw.mkdir(); parsed.mkdir(); records.mkdir()
    http = g.PilotHTTP(raw, spec['maximum_network_requests'])
    with (ROOT/spec['candidate_queue']).open() as f:
        tasks = ordered_documents(list(csv.DictReader(f)))
    g.check(len(tasks) == spec['expected_documents'], 'Document scope changed')
    manifest, summaries, consecutive_pdf_failures = [], [], 0
    for index, row in enumerate(tasks):
        result = dict(**row, index=index, semantic_reviewed=False, visual_reviewed=False,
                      source_status='UNATTEMPTED_AFTER_STOP', texts_are_not_status_evidence=True)
        cached = cache['exact_url_cache'].get(row['url'])
        if cached:
            result.update(source_file=cached['file'], source_sha256=cached['sha256'],
                          source_kind='EXACT_URL_FROZEN_CACHE', provenance_catalog=cached['catalog'])
        elif not http.stopped:
            try:
                body, receipt = http.request('GET', row['url'])
                result.update(source_file=receipt['file'], source_sha256=receipt['sha256'],
                              source_kind='NEW_PRIMARY_RESPONSE', receipt=receipt)
            except Exception as exc:
                result.update(source_status='SOURCE_REQUEST_FAILED', error=type(exc).__name__+': '+str(exc)[:500])
        if result.get('source_file'):
            try:
                pages = source_pages(ROOT/result['source_file'])
                pagepath = parsed/(row['announcement_id']+'.json'); g.write_json(pagepath, pages)
                passages = passage_candidates(pages)
                result.update(source_status='PDF_TEXT_EXTRACTED_NOT_REVIEWED', pages_file=str(pagepath.relative_to(ROOT)),
                              pages_sha256=g.sha(pagepath), pages=len(pages),
                              extracted_characters=sum(len(p['text']) for p in pages),
                              pages_with_state_terms=passages)
                consecutive_pdf_failures = 0
            except Exception as exc:
                result.update(source_status='PDF_UNSUPPORTED_OR_EXTRACTION_FAILED', error=type(exc).__name__+': '+str(exc)[:500])
                consecutive_pdf_failures += 1
                if consecutive_pdf_failures >= spec['consecutive_pdf_failure_stop']:
                    http.stopped = http.stopped or 'CONSECUTIVE_PDF_FAILURES'
        path = records/f'{index:04d}.json'; g.write_json(path, result)
        manifest.append(dict(index=index, symbol=row['symbol'], announcement_id=row['announcement_id'],
                             url=row['url'], source_status=result['source_status'],
                             file=str(path.relative_to(ROOT)), sha256=g.sha(path)))
        summaries.append(dict(index=index, symbol=row['symbol'], announcement_id=row['announcement_id'],
                              published_date=row['published_date'], title=row['title'],
                              source_status=result['source_status'], source_kind=result.get('source_kind'),
                              pages=result.get('pages'), pages_with_state_terms=len(result.get('pages_with_state_terms', [])),
                              extracted_characters=result.get('extracted_characters'),
                              semantic_reviewed=False, source_file=result.get('source_file'),
                              source_sha256=result.get('source_sha256'), pages_file=result.get('pages_file'),
                              pages_sha256=result.get('pages_sha256'), error=result.get('error')))
        if (index+1) % 25 == 0 or index+1 == len(tasks):
            print('DOCUMENTS', index+1, '/', len(tasks), 'requests', http.calls,
                  'statuses', dict(Counter(r['source_status'] for r in manifest)), 'stop', http.stopped, flush=True)
    g.write_json(public/'document_manifest.json', manifest)
    with (public/'documents.csv').open('x', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(summaries[0]), lineterminator='\n')
        writer.writeheader(); writer.writerows(summaries)
    summary = dict(phase='v62-complete-frozen-document-acquisition', registration_commit=commit,
                   completed_at=datetime.now(timezone.utc).isoformat(), expected_documents=len(tasks),
                   source_status_counts=dict(Counter(r['source_status'] for r in manifest)), requests=http.calls,
                   reused_exact_url_pdf=sum(r['source_kind'] == 'EXACT_URL_FROZEN_CACHE' for r in summaries),
                   extracted_pages=sum(r['pages'] or 0 for r in summaries),
                   extracted_characters=sum(r['extracted_characters'] or 0 for r in summaries),
                   source_stop=http.stopped, model_retrained=False, new_quotes=0, new_fills=0,
                   newly_semantically_reviewed_documents=0, qualified_win_rate=None,
                   whole_history_net_metrics=None, status='PAPER_ONLY_BLOCKED')
    g.write_json(public/'collection_summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    collect()
