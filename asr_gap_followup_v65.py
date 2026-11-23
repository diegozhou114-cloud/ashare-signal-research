"""A separate, finite supplement for original unattempted CNINFO document URLs."""
from collections import Counter
import csv
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import subprocess

from asr_gap_documents_v62 import passage_candidates, source_pages
from asr_gap_sources_v60 import PilotHTTP, check, sha, write_json

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v65_unattempted_documents.json'


def selected_tasks(pending, old_requests, used, cap):
    tasks = [r for r in pending if r['source_status'] == 'UNATTEMPTED_AFTER_STOP']
    check(used == len(old_requests) and used <= cap, 'Prior source accounting mismatch')
    check(len(tasks) <= cap-used, 'Supplement would extend original cumulative request cap')
    check([int(r['index']) for r in tasks] == sorted(int(r['index']) for r in tasks), 'Original order changed')
    urls = [r['url'] for r in tasks]
    check(len(set(urls)) == len(urls), 'Duplicate supplement URL')
    check(not set(urls) & {r['url'] for r in old_requests}, 'Previously attempted URL cannot be retried')
    check(all(url.startswith('https://static.cninfo.com.cn/finalpage/') for url in urls), 'Unregistered source host/path')
    return tasks


def acquire(tasks, http, data, extract=source_pages):
    manifest, consecutive_failures = [], 0
    pages_dir, documents_dir = data/'pages', data/'documents'
    pages_dir.mkdir(); documents_dir.mkdir()
    for sequence, original in enumerate(tasks):
        row = dict(original_pending_row=original, supplement_sequence=sequence,
                   original_index=int(original['index']), symbol=original['symbol'],
                   announcement_id=original['announcement_id'], url=original['url'],
                   source_status='UNATTEMPTED_AFTER_SUPPLEMENT_STOP', semantic_reviewed=False,
                   visual_reviewed=False, texts_are_not_status_evidence=True)
        if not http.stopped:
            try:
                body, receipt = http.request('GET', original['url'])
                row.update(source_file=receipt['file'], source_sha256=receipt['sha256'], receipt=receipt)
            except Exception as exc:
                row.update(source_status='SOURCE_REQUEST_FAILED', error=type(exc).__name__+': '+str(exc)[:500])
                http.stopped = http.stopped or row['error']
            if row.get('source_file'):
                try:
                    pages = extract(ROOT/row['source_file'])
                    path = pages_dir/(row['announcement_id']+'.json')
                    write_json(path, pages)
                    row.update(source_status='PDF_TEXT_EXTRACTED_NOT_REVIEWED', pages_file=str(path.relative_to(ROOT)),
                               pages_sha256=sha(path), pages=len(pages),
                               extracted_characters=sum(len(p['text']) for p in pages),
                               pages_with_state_terms=passage_candidates(pages))
                    consecutive_failures = 0
                except Exception as exc:
                    row.update(source_status='PDF_UNSUPPORTED_OR_EXTRACTION_FAILED', error=type(exc).__name__+': '+str(exc)[:500])
                    consecutive_failures += 1
                    if consecutive_failures >= 3:
                        http.stopped = http.stopped or 'CONSECUTIVE_PDF_FAILURES'
        checkpoint = documents_dir/f'{sequence:03d}.json'
        write_json(checkpoint, row)
        manifest.append(dict(supplement_sequence=sequence, original_index=row['original_index'],
                             symbol=row['symbol'], announcement_id=row['announcement_id'], url=row['url'],
                             source_status=row['source_status'], file=str(checkpoint.relative_to(ROOT)), sha256=sha(checkpoint)))
        if (sequence+1) % 25 == 0 or sequence+1 == len(tasks):
            print('SUPPLEMENT', sequence+1, '/', len(tasks), 'new requests', http.calls,
                  'statuses', dict(Counter(r['source_status'] for r in manifest)), 'stop', http.stopped, flush=True)
    return manifest


def read(path):
    return json.loads((ROOT/path).read_text())


def collect():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    check(bool(commit), 'Supplement protocol must be committed before any HTTP request')
    spec = read(SPEC)
    for path in [SPEC] + spec['frozen_implementation_files']:
        check((ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT),
              'Supplement implementation differs from preregistration: '+path)
    for path, digest in spec['input_sha256'].items():
        check(sha(ROOT/path) == digest, 'Original frozen evidence changed: '+path)
    with (ROOT/spec['original_pending_queue']).open() as handle:
        pending = list(csv.DictReader(handle))
    old_receipts = sorted((read(str(p.relative_to(ROOT))) for p in (ROOT/spec['original_http_directory']).glob('http*.json')),
                          key=lambda r: r['index'])
    check([r['index'] for r in old_receipts] == list(range(len(old_receipts))), 'Original receipt identities changed')
    old_summary = read(spec['original_summary'])
    check(old_summary['requests'] == spec['prior_requests_used'] == 1474, 'Prior request count changed')
    original_protocol = read(spec['original_protocol'])
    check(original_protocol['maximum_network_requests'] == spec['original_cumulative_request_cap'] == 1717,
          'Original cumulative cap changed')
    tasks = selected_tasks(pending, old_receipts, spec['prior_requests_used'], spec['original_cumulative_request_cap'])
    check(tasks == spec['tasks'] and len(tasks) == spec['expected_supplement_documents'] == 243, 'Supplement task scope changed')
    check(spec['maximum_new_requests'] == len(tasks) == spec['original_cumulative_request_cap']-spec['prior_requests_used'],
          'Supplement must stay inside original unspent capacity')
    check(read(spec['original_verification'])['status'] == 'PASS_SOURCE_INTEGRITY_ONLY', 'Original source audit not passed')
    public, data = ROOT/spec['output'], ROOT/spec['data_output']
    public.mkdir(exist_ok=False); data.mkdir(parents=True, exist_ok=False)
    lock = (data/'run.lock').open('x'); fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    raw = data/'http'; raw.mkdir()
    http = PilotHTTP(raw, spec['maximum_new_requests'])
    manifest = acquire(tasks, http, data)
    write_json(public/'document_manifest.json', manifest)
    rows = [read(r['file']) for r in manifest]
    summary = dict(phase='v65-separate-original-unattempted-document-supplement', registration_commit=commit,
                   completed_at=datetime.now(timezone.utc).isoformat(), expected_documents=len(tasks),
                   source_status_counts=dict(Counter(r['source_status'] for r in manifest)),
                   original_requests_used=spec['prior_requests_used'], new_requests=http.calls,
                   cumulative_requests=spec['prior_requests_used']+http.calls,
                   original_cumulative_request_cap=spec['original_cumulative_request_cap'],
                   original_failed_tasks_preserved_not_retried=1, original_stop_record_preserved=True,
                   extracted_pages=sum(r.get('pages', 0) for r in rows),
                   extracted_characters=sum(r.get('extracted_characters', 0) for r in rows),
                   source_stop=http.stopped, no_old_run_restarted=True, no_cumulative_budget_reset=True,
                   newly_semantically_reviewed_documents=0, newly_verified_exact_dates=0,
                   new_market_requests=0, new_quotes=0, new_fills=0, new_account_replays=0,
                   model_changed=False, qualified_win_rate=None, whole_history_net_metrics=None,
                   status='PAPER_ONLY_BLOCKED')
    check(summary['cumulative_requests'] <= spec['original_cumulative_request_cap'], 'Cumulative request cap exceeded')
    write_json(public/'collection_summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    collect()
