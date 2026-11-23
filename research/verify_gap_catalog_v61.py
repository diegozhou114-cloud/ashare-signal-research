"""Independently audit complete source scope and append bounded state evidence."""
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = 'research/asr_v61_evidence_contract.json'
MARKERS = '停牌|复牌|恢复交易|退市|风险警示|特别处理|撤销|更正|补充|修订'
CONFIRMED = {'PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE', 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE'}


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


def write_csv(path, rows):
    with Path(path).open('x', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader(); writer.writerows(rows)


def bounded_contains(symbol, day, evidence):
    end = evidence.get('confirmed_through_inclusive')
    return end is not None and symbol == evidence['symbol'] and evidence['start_date'] <= day <= end


def proof_checked(proof, documents):
    doc = documents[proof['announcement_id']]
    check((proof['source_file'], proof['source_sha256']) == (doc['receipt']['file'], doc['receipt']['sha256']), 'Wrong primary source')
    for key in ('url', 'published_date', 'pages_file', 'pages_sha256'):
        check(proof[key] == doc[key], 'Wrong document association')
    for path, digest in [(proof['source_file'], proof['source_sha256']), (proof['pages_file'], proof['pages_sha256']),
                         (proof['visual_file'], proof['visual_sha256'])]:
        check(sha(ROOT/path) == digest, 'Source file changed')
    page = read(proof['pages_file'])[proof['page']-1]['text']
    check(0 <= proof['start'] < proof['end'] <= len(page) and page[proof['start']:proof['end']] == proof['quote'], 'Source quote mismatch')
    check(proof['visually_reviewed'] is True, 'No visual-review attestation')


def audit():
    own_commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', CONTRACT], cwd=ROOT, text=True).strip()
    check(own_commit, 'Audit must be committed before publication')
    for path in (CONTRACT, 'research/verify_gap_catalog_v61.py', 'research/asr_v61_reviewed_continuations.json', 'test_gap_evidence_v61.py'):
        check((ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', own_commit+':'+path], cwd=ROOT), 'Unfrozen audit/review')
    contract = read(CONTRACT)
    for path, digest in contract['sha256'].items():
        check(sha(ROOT/path) == digest, 'Changed registered evidence: '+path)
    spec = read('research/asr_v61_gap_catalog.json')
    prior_paths = subprocess.check_output(['git', 'ls-tree', '-r', '--name-only', spec['preserve_base_commit']], cwd=ROOT, text=True).splitlines()
    changed = subprocess.check_output(['git', 'diff', spec['preserve_base_commit'], '--name-only'], cwd=ROOT, text=True).splitlines()
    check(not set(prior_paths).intersection(changed), 'Prior tracked source/result changed')
    for path, digest in spec['input_sha256'].items():
        check(sha(ROOT/path) == digest, 'Source collection input changed')
    public = ROOT/spec['output']
    collector_files = ['directory_manifest.json', 'collection_summary.json', 'candidate_documents.csv', 'continuation_documents.json']
    source_commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', str(Path(spec['output'])/'directory_manifest.json')], cwd=ROOT, text=True).strip()
    check(source_commit, 'Collection result not sealed')
    for name in collector_files:
        rel = str(Path(spec['output'])/name)
        check((ROOT/rel).read_bytes() == subprocess.check_output(['git', 'show', source_commit+':'+rel], cwd=ROOT), 'Collection result changed')
    summary = read(str(Path(spec['output'])/'collection_summary.json'))
    manifest = read(str(Path(spec['output'])/'directory_manifest.json'))
    remaining = csv_rows(spec['remaining_dates'])
    expected_dates = {(r['symbol'], r['exact_date']) for r in remaining}
    seen_dates, source_rows, raw_count, aliases = set(), {}, 0, 0
    new_posts, coverage = set(), []
    for index, entry in enumerate(manifest):
        check(entry['index'] == index, 'Directory order changed')
        check(all(entry[k] == spec['queries'][index][k] for k in spec['queries'][index]), 'Query identity changed')
        days = [date.fromisoformat(d) for d in entry['exact_dates']]
        check(days == sorted(set(days)) and entry['query_start'] == (days[0]-timedelta(days=45)).isoformat()
              and entry['query_end'] == (days[-1]+timedelta(days=45)).isoformat(), 'Window union changed')
        check(all((b-a).days <= 91 for a, b in zip(days, days[1:])), 'Disconnected windows merged')
        identities = {(entry['symbol'], d.isoformat()) for d in days}
        check(not identities.intersection(seen_dates), 'Exact-date task repeated')
        seen_dates.update(identities)
        check(sha(ROOT/entry['file']) == entry['sha256'], 'Directory file changed')
        directory = read(entry['file']); unique, total, count, alias_count = {}, None, 0, 0
        for number, receipt in enumerate(directory['pages'], 1):
            check(sha(ROOT/receipt['file']) == receipt['sha256'], 'Raw directory response changed')
            if directory.get('scope') != 'EXACT_CACHED_V60_WINDOW':
                new_posts.add(receipt['file'])
            form = receipt['data']
            check(form['pageNum'] == str(number) and form['pageSize'] == '30' and form['searchkey'] == '', 'Query narrowed/reordered')
            check(form['stock'].split(',')[0] == entry['symbol'][2:] and form['seDate'] == entry['query_start']+'~'+entry['query_end'], 'Wrong query security/window')
            payload = read(receipt['file']); reported = payload['totalAnnouncement']
            check(type(reported) is int and reported >= 0 and (total is None or total == reported), 'Raw total changed')
            total = reported; batch = payload['announcements'] or []
            check(len(batch) == min(30, max(0, total-(number-1)*30)), 'Raw page truncated')
            count += len(batch)
            for row in batch:
                day = datetime.fromtimestamp(row['announcementTime']/1000, ZoneInfo('Asia/Shanghai')).date().isoformat()
                check(row['secCode'] == entry['symbol'][2:] and entry['query_start'] <= day <= entry['query_end'], 'Wrong raw source security/date')
                ident = row['announcementId']
                if ident in unique:
                    check(unique[ident] == row, 'Conflicting raw duplicate')
                    alias_count += 1
                else:
                    unique[ident] = row
                if re.search(MARKERS, row['announcementTitle']):
                    key = (entry['symbol'], ident)
                    record = source_rows.setdefault(key, dict(raw=row, groups=set(), dates=set(), complete=True))
                    check(all(record['raw'][k] == row[k] for k in ('announcementTitle', 'adjunctUrl', 'announcementTime')), 'Cross-query raw metadata conflict')
                    record['groups'].add(index); record['dates'].update(entry['exact_dates'])
                    record['complete'] &= directory['directory_complete']
        check(len(unique) == entry['unique_rows'] and alias_count == entry['aliases'], 'Unique/alias count mismatch')
        if entry['directory_complete']:
            check(count == total == entry['total'] == len(unique)+alias_count, 'Incomplete source declared complete')
        check({r['announcement_id'] for r in directory['rows']} == set(unique), 'Canonical raw announcement lost')
        raw_count += count; aliases += alias_count
        coverage.extend(dict(symbol=entry['symbol'], exact_date=d, query_index=index,
                             directory_complete=entry['directory_complete'], raw_announcements=count,
                             status_is_verified_by_title=False) for d in entry['exact_dates'])
    check(len(manifest) == len(spec['queries']) == 275 and seen_dates == expected_dates and len(expected_dates) == 317, 'Full remaining-date scope dropped')
    candidates = csv_rows(str(Path(spec['output'])/'candidate_documents.csv'))
    check(len(candidates) == len(source_rows) == summary['candidate_document_count'], 'PDF-candidate count mismatch')
    for row in candidates:
        record = source_rows[(row['symbol'], row['announcement_id'])]; raw = record['raw']
        check(row['title'] == raw['announcementTitle'] and row['url'] == 'https://static.cninfo.com.cn/'+raw['adjunctUrl'], 'Candidate source changed')
        check(row['query_indices'] == '|'.join(map(str, sorted(record['groups']))) and
              row['associated_exact_dates'] == '|'.join(sorted(record['dates'])), 'Candidate association dropped')
        check(row['full_directory'] == str(record['complete']), 'Candidate completeness changed')
    metadata = [json.loads(p.read_text()) for p in sorted((ROOT/spec['data_output']/'http').glob('http*.json'))]
    check(len(metadata) == summary['requests'] <= spec['maximum_requests'], 'Request budget/count mismatch')
    check([r['index'] for r in metadata] == list(range(len(metadata))), 'Missing request receipt')
    for r in metadata:
        if r.get('file'):
            check(sha(ROOT/r['file']) == r['sha256'], 'HTTP response changed')
        if summary['source_stop'] is None:
            check(r.get('error') is None and r['status'] == 200, 'Unreported HTTP failure')
    success_posts = {r['file'] for r in metadata if r['method'] == 'POST' and r.get('error') is None}
    check(success_posts == new_posts, 'Unregistered or dropped POST request')

    documents = read(str(Path(spec['output'])/'continuation_documents.json'))
    check(len(documents) == len(spec['continuation_documents']) == 4, 'Continuation document dropped')
    for expected, document in zip(spec['continuation_documents'], documents):
        check(all(document[k] == expected[k] for k in expected), 'Continuation source identity changed')
        check(document['receipt']['url'] == expected['url'] and document['receipt']['status'] == 200, 'Wrong PDF response')
        check((ROOT/document['receipt']['file']).read_bytes().startswith(b'%PDF-'), 'Non-PDF continuation')
        check(sha(ROOT/document['pages_file']) == document['pages_sha256'] and
              len(read(document['pages_file'])) == document['pages'], 'Continuation extraction changed')
    check({r['file'] for r in metadata if r['method'] == 'GET'} == {d['receipt']['file'] for d in documents}, 'Unregistered GET request')
    docmap = {d['announcement_id']: d for d in documents}
    review = read('research/asr_v61_reviewed_continuations.json')
    evidence = review['bounded_suspension']
    for event in evidence['confirmations']:
        for key in ('ongoing_clause', 'asof_clause'):
            proof_checked(event[key], docmap)
        check(event['signature_date'] == event['confirmed_through_inclusive'] <= event['ongoing_clause']['published_date'], 'As-of/publication clock mixed')
        check('已自2024年5月6日开市起停牌' in re.sub(r'\s+', '', event['ongoing_clause']['quote']), 'No affirmative ongoing-state clause')
        y, m, d = map(int, event['confirmed_through_inclusive'].split('-'))
        check(f'截至{y}年{m}月{d}日' in re.sub(r'\s+', '', event['asof_clause']['quote']), 'Source as-of date mismatch')
    check(evidence['confirmed_through_inclusive'] == max(r['confirmed_through_inclusive'] for r in evidence['confirmations']), 'Unsupported bounded end')
    for proof in review['sh600321']['evidence']:
        proof_checked(proof, docmap)
    check(review['sh600321']['resume_date'] is None and review['sh600321']['exact_date_state'].startswith('UNRESOLVED'), 'Delisting mistaken for exact-day suspension proof')

    inventory = []
    for row in csv_rows('reports_v3/asr_v60/exact_date_inventory.csv'):
        state = row['evidence_state']
        if bounded_contains(row['symbol'], row['exact_date'], evidence):
            check(state not in CONFIRMED, 'Unexpected overlapping prior state')
            state = 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE'
        inventory.append(dict(row, current_evidence_state=state, bounded_confirmed_through=
                              evidence['confirmed_through_inclusive'] if state == 'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE' else ''))
    states = {(r['symbol'], r['exact_date']): r['current_evidence_state'] for r in inventory}
    legs = []
    for row in csv_rows('reports_v3/asr_v59/unresolved_top20_legs.csv'):
        state = states.get((row['symbol'], row['exact_benchmark_date'])) if row['leg_status'].startswith('EXACT_BAR_MISSING_') else None
        constraint = 'SOURCE_UNRESOLVED' if state else 'ORIGINAL_LEG_STATE_RETAINED'
        if state in CONFIRMED:
            constraint = 'REJECT_ENTRY_NO_FILL' if row['leg'] == 'entry' else 'RETRY_SUBSEQUENT_BENCHMARK_OPENS_SUBJECT_TO_SOURCE_CHECKS'
        legs.append(dict(row, current_exact_date_evidence_state=state or 'ORIGINAL_LEG_STATE_RETAINED',
                         required_execution_constraint=constraint, fills_added=False, source_used_to_rerank=False))
    pending = [r for r in inventory if r['current_evidence_state'] not in CONFIRMED]
    result = dict(status='PASS' if summary['source_stop'] is None else 'VERIFIED_INCOMPLETE_SOURCE',
                  registration_commit=summary['registration_commit'], source_result_commit=source_commit,
                  audit_freeze_commit=own_commit, preserved_prior_tracked_files=len(prior_paths),
                  exact_dates=317, query_windows=275, complete_query_windows=sum(m['directory_complete'] for m in manifest),
                  covered_dates_with_complete_directories=sum(r['directory_complete'] for r in coverage),
                  raw_directory_rows=raw_count, identical_alias_rows=aliases, candidate_documents=len(candidates),
                  requests=len(metadata), source_stop=summary['source_stop'],
                  full_original_exact_date_inventory=len(inventory), original_legs=len(legs),
                  current_exact_date_evidence_counts=dict(Counter(r['current_evidence_state'] for r in inventory)),
                  remaining_unresolved_exact_dates=len(pending),
                  execution_constraint_counts=dict(Counter(r['required_execution_constraint'] for r in legs)),
                  new_quotes=0, new_fills=0, new_account_replays=0, parameters_changed=False,
                  qualified_win_rate=None, whole_history_net_metrics=None)
    write_csv(public/'exact_date_source_coverage.csv', sorted(coverage, key=lambda r: (r['symbol'], r['exact_date'])))
    write_csv(public/'updated_exact_date_inventory.csv', inventory)
    write_csv(public/'remaining_exact_dates.csv', pending)
    write_csv(public/'execution_constraints.csv', legs)
    with (public/'verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    audit()
