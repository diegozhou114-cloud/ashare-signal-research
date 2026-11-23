"""Audit the separate supplement, original stop and cumulative source accounting."""
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.verify_gap_documents_v62 import ordered_receipts

SPEC = 'research/asr_v65_unattempted_documents.json'


def read(path):
    return json.loads((ROOT/path).read_text())


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def rows(path):
    with (ROOT/path).open() as handle:
        return list(csv.DictReader(handle))


def write_csv(path, records, fields):
    with (ROOT/path).open('x', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader(); writer.writerows(records)


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    assert commit and (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    return commit


def verify():
    registration = sealed(SPEC); spec = read(SPEC)
    for path in spec['frozen_implementation_files'] + [spec['precollection_tests']]:
        assert (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', registration+':'+path], cwd=ROOT)
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    tests = read(spec['precollection_tests'])
    assert tests['status'] == 'PASS' and tests['tests_run'] == 10 and tests['exit_code'] == 0
    for path, digest in tests['implementation_sha256'].items():
        assert sha(path) == digest
    assert read(spec['original_verification'])['status'] == 'PASS_SOURCE_INTEGRITY_ONLY'
    old_summary = read(spec['original_summary'])
    old_protocol = read(spec['original_protocol'])
    assert old_summary['requests'] == spec['prior_requests_used'] == 1474
    assert old_protocol['maximum_network_requests'] == spec['original_cumulative_request_cap'] == 1717
    old_requests = ordered_receipts(ROOT/spec['original_http_directory'])
    assert len(old_requests) == 1474 and old_requests[-1].get('error')
    pending = rows(spec['original_pending_queue'])
    tasks = [r for r in pending if r['source_status'] == 'UNATTEMPTED_AFTER_STOP']
    failed = [r for r in pending if r['source_status'] == 'SOURCE_REQUEST_FAILED']
    assert tasks == spec['tasks'] and len(tasks) == spec['maximum_new_requests'] == 243
    assert len(failed) == 1 and failed[0] == spec['retained_original_failed_task']
    assert [int(r['index']) for r in tasks] == sorted(int(r['index']) for r in tasks)
    assert len({r['url'] for r in tasks}) == len(tasks)
    assert not {r['url'] for r in tasks} & {r['url'] for r in old_requests}
    out, data = spec['output'], spec['data_output']
    results = [out+'/document_manifest.json', out+'/collection_summary.json']
    result_commits = [sealed(p) for p in results]
    assert len(set(result_commits)) == 1 and result_commits[0] != registration
    assert subprocess.run(['git', 'merge-base', '--is-ancestor', registration, result_commits[0]], cwd=ROOT).returncode == 0
    manifest = read(results[0]); summary = read(results[1])
    requests = ordered_receipts(ROOT/data/'http')
    assert len(requests) == summary['new_requests'] <= 243
    assert summary['cumulative_requests'] == 1474+len(requests) <= 1717
    assert [r['url'] for r in requests] == [t['url'] for t in tasks[:len(requests)]]
    assert len(manifest) == summary['expected_documents'] == 243
    for receipt in requests:
        assert receipt['method'] == 'GET' and receipt['data'] is None
        if receipt.get('file'):
            assert sha(receipt['file']) == receipt['sha256']
    errors = [r for r in requests if r.get('error')]
    assert not errors or (len(errors) == 1 and errors[0] == requests[-1])
    assert not errors or summary['source_stop'] == errors[0]['error']
    acquired, characters, candidates, page_counts = 0, 0, [], []
    records = {}; statuses = Counter(); successful_files = set()
    for sequence, (task, entry) in enumerate(zip(tasks, manifest)):
        assert entry['supplement_sequence'] == sequence and entry['original_index'] == int(task['index'])
        assert all(entry[k] == task[k] for k in ['symbol', 'announcement_id', 'url'])
        assert sha(entry['file']) == entry['sha256']
        record = read(entry['file']); records[entry['original_index']] = record
        assert record['original_pending_row'] == task
        assert record['source_status'] == entry['source_status']
        assert record['supplement_sequence'] == sequence and record['original_index'] == int(task['index'])
        assert record['semantic_reviewed'] is record['visual_reviewed'] is False
        assert record['texts_are_not_status_evidence'] is True
        statuses[record['source_status']] += 1
        if sequence >= len(requests):
            assert record['source_status'] == 'UNATTEMPTED_AFTER_SUPPLEMENT_STOP'
        elif requests[sequence].get('error'):
            assert record['source_status'] == 'SOURCE_REQUEST_FAILED'
        else:
            receipt = requests[sequence]
            assert record['receipt'] == receipt
            assert record['source_file'] == receipt['file'] and record['source_sha256'] == receipt['sha256']
            successful_files.add(record['source_file'])
        if record['source_status'] != 'PDF_TEXT_EXTRACTED_NOT_REVIEWED':
            continue
        assert sha(record['source_file']) == record['source_sha256']
        assert (ROOT/record['source_file']).read_bytes().startswith(b'%PDF-')
        assert sha(record['pages_file']) == record['pages_sha256']
        pages = read(record['pages_file'])
        assert [p['page'] for p in pages] == list(range(1, len(pages)+1)) and len(pages) == record['pages']
        chars = sum(len(p['text']) for p in pages)
        assert chars == record['extracted_characters']
        terms = []
        for page in pages:
            hits = list(re.finditer('停牌|复牌|恢复交易|退市风险警示|终止上市', page['text']))
            if hits:
                terms.append(dict(page=page['page'], occurrence_count=len(hits),
                                  spans=[dict(start=h.start(), end=h.end()) for h in hits]))
                candidates.append(dict(symbol=task['symbol'], announcement_id=task['announcement_id'],
                    published_date=task['published_date'], title=task['title'], associated_exact_dates=task['associated_exact_dates'],
                    page=page['page'], source_file=record['source_file'], source_sha256=record['source_sha256'],
                    pages_file=record['pages_file'], pages_sha256=record['pages_sha256'], semantic_reviewed=False))
        assert terms == record['pages_with_state_terms']
        independent_pages = len(PdfReader(ROOT/record['source_file']).pages)
        assert independent_pages == len(pages)
        page_counts.append(dict(original_index=entry['original_index'], announcement_id=task['announcement_id'],
                                extracted_pages=len(pages), independent_pages=independent_pages))
        acquired += len(pages); characters += chars
    assert successful_files == {r['file'] for r in requests if not r.get('error')}
    if summary['source_stop'] == 'CONSECUTIVE_PDF_FAILURES':
        assert len(requests) >= 3 and not errors
        assert all(manifest[i]['source_status'] == 'PDF_UNSUPPORTED_OR_EXTRACTION_FAILED'
                   for i in range(len(requests)-3, len(requests)))
    elif not errors:
        assert summary['source_stop'] is None and len(requests) == 243
    assert dict(statuses) == summary['source_status_counts']
    assert acquired == summary['extracted_pages'] and characters == summary['extracted_characters']
    old_manifest = read(spec['original_document_manifest'])
    assert len(old_manifest) == 1734
    accounting, coverage = [], defaultdict(set)
    for index, entry in enumerate(old_manifest):
        assert entry['index'] == index and sha(entry['file']) == entry['sha256']
        old = read(entry['file']); current = records.get(index)
        assert old['source_status'] == entry['source_status']
        for field, digest_field in [('source_file', 'source_sha256'), ('pages_file', 'pages_sha256')]:
            if old.get(field):
                assert sha(old[field]) == old[digest_field]
        effective = current['source_status'] if current else old['source_status']
        chosen = current or old
        if effective == 'PDF_TEXT_EXTRACTED_NOT_REVIEWED':
            for day in old['associated_exact_dates'].split('|'):
                coverage[(old['symbol'], day)].add(old['announcement_id'])
        accounting.append(dict(original_index=index, symbol=old['symbol'], announcement_id=old['announcement_id'],
            url=old['url'], associated_exact_dates=old['associated_exact_dates'], original_source_status=old['source_status'],
            supplement_source_status=current['source_status'] if current else '', effective_acquisition_status=effective,
            original_checkpoint=entry['file'], original_checkpoint_sha256=entry['sha256'],
            effective_source_file=chosen.get('source_file', ''), effective_source_sha256=chosen.get('source_sha256', ''),
            semantic_reviewed=False, exact_date_state_verified=False))
    failed_index = int(failed[0]['index'])
    assert failed_index not in records and accounting[failed_index]['effective_acquisition_status'] == 'SOURCE_REQUEST_FAILED'
    remaining = rows('reports_v3/asr_v61/remaining_exact_dates.csv')
    assert len(remaining) == 316
    date_coverage = [dict(symbol=r['symbol'], exact_date=r['exact_date'],
                         acquired_candidate_documents=len(coverage[(r['symbol'], r['exact_date'])]),
                         exact_date_state_verified=False) for r in remaining]
    assert summary['original_failed_tasks_preserved_not_retried'] == 1
    assert summary['original_stop_record_preserved'] is summary['no_old_run_restarted'] is summary['no_cumulative_budget_reset'] is True
    for field in ['newly_semantically_reviewed_documents', 'newly_verified_exact_dates', 'new_market_requests',
                  'new_quotes', 'new_fills', 'new_account_replays']:
        assert summary[field] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None and summary['model_changed'] is False
    assert summary['registration_commit'] == registration and summary['original_requests_used'] == 1474
    assert summary['original_cumulative_request_cap'] == 1717
    assert all(s.startswith('A\t') for s in subprocess.check_output(
        ['git', 'diff', '--name-status', spec['preserve_base_commit']], cwd=ROOT, text=True).splitlines())
    assert sha('research/macos_sim_probe.swift') == spec['unrelated_swift_sha256']
    write_csv(out+'/all_original_source_accounting.csv', accounting, list(accounting[0]))
    write_csv(out+'/unresolved_date_source_coverage.csv', date_coverage, list(date_coverage[0]))
    write_csv(out+'/candidate_state_pages.csv', candidates,
              ['symbol', 'announcement_id', 'published_date', 'title', 'associated_exact_dates', 'page',
               'source_file', 'source_sha256', 'pages_file', 'pages_sha256', 'semantic_reviewed'])
    write_csv(out+'/independent_pdf_page_counts.csv', page_counts,
              ['original_index', 'announcement_id', 'extracted_pages', 'independent_pages'])
    result = dict(status='PASS_SEPARATE_SUPPLEMENT_SOURCE_INTEGRITY_ONLY', registration_commit=registration,
                  result_commit=result_commits[0], original_source_tasks_preserved=1734, supplement_tasks=243,
                  original_requests_preserved=1474, new_requests=len(requests), cumulative_requests=1474+len(requests),
                  cumulative_request_cap=1717, original_failed_tasks_retained_not_retried=1,
                  supplement_source_status_counts=dict(statuses), effective_source_status_counts=dict(Counter(r['effective_acquisition_status'] for r in accounting)),
                  new_pdfs_independently_page_count_checked=len(page_counts), new_pdf_pages_checked=acquired,
                  new_candidate_state_pages=len(candidates), original_unresolved_dates_preserved=316,
                  exact_dates_with_acquired_candidates=sum(r['acquired_candidate_documents'] > 0 for r in date_coverage),
                  newly_semantically_reviewed_documents=0, newly_verified_exact_dates=0,
                  old_v64_reviews_unchanged=True, new_market_requests=0, new_fills=0, new_account_replays=0,
                  qualified_win_rate=None, whole_history_net_metrics=None,
                  output_sha256={name:sha(out+'/'+name) for name in
                     ['all_original_source_accounting.csv', 'unresolved_date_source_coverage.csv',
                      'candidate_state_pages.csv', 'independent_pdf_page_counts.csv', 'document_manifest.json', 'collection_summary.json']})
    with (ROOT/out/'verification.json').open('x') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    verify()
