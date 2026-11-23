"""Full unresolved-date announcement directories; preserve every task and failure."""
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta, timezone
import io
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader

import asr_gap_sources_v60 as g

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v61_gap_catalog.json'
MARKERS = ('停牌', '复牌', '恢复交易', '退市', '风险警示', '特别处理', '撤销', '更正', '补充', '修订')


def merged_queries(rows):
    by_symbol = defaultdict(list)
    for row in rows:
        by_symbol[row['symbol']].append(date.fromisoformat(row['exact_date']))
    result = []
    for symbol, days in sorted(by_symbol.items()):
        g.check(len(days) == len(set(days)), 'Duplicate exact-date task')
        current = None
        for day in sorted(days):
            start, end = day-timedelta(days=45), day+timedelta(days=45)
            if current and start <= date.fromisoformat(current['query_end'])+timedelta(days=1):
                current['query_end'] = max(end, date.fromisoformat(current['query_end'])).isoformat()
                current['exact_dates'].append(day.isoformat())
            else:
                current = dict(symbol=symbol, query_start=start.isoformat(), query_end=end.isoformat(),
                               exact_dates=[day.isoformat()])
                result.append(current)
    return sorted(result, key=lambda r: (r['exact_dates'][0], r['symbol']))


def append_page(payload, task, number, total, raw_seen):
    count = payload.get('totalAnnouncement')
    g.check(type(count) is int and count >= 0 and (total is None or count == total), 'Invalid/changed directory total')
    raw = payload.get('announcements')
    if count == 0 and raw is None:
        raw = []
    g.check(isinstance(raw, list) and len(raw) == min(30, max(0, count-(number-1)*30)), 'Truncated directory page')
    rows, aliases = [], []
    for offset, item in enumerate(raw):
        # Reuse the single-record identity/clock/path validator, retaining raw pagination counts separately.
        _, normalized = g.checked_page(dict(totalAnnouncement=1, announcements=[item]),
                                       dict(task, exact_date=task['exact_dates'][0]), 1)
        ident = item['announcementId']
        if ident in raw_seen:
            g.check(raw_seen[ident] == item, 'Conflicting duplicate directory metadata')
            aliases.append(dict(announcement_id=ident, page=number, row=offset, all_raw_fields_identical=True))
        else:
            raw_seen[ident] = item
            rows.extend(normalized)
    return count, rows, aliases, len(raw)


def load_spec():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    g.check(bool(commit), 'Collection protocol is not committed')
    for file in (SPEC, 'asr_gap_catalog_v61.py', 'test_gap_catalog_v61.py'):
        g.check((ROOT/file).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+file], cwd=ROOT),
                'Implementation changed after registration')
    spec = json.loads((ROOT/SPEC).read_text())
    for path, digest in spec['input_sha256'].items():
        g.check(g.sha(ROOT/path) == digest, 'Frozen input changed: '+path)
    for path, digest in json.loads((ROOT/spec['prior_review_contract']).read_text())['sha256'].items():
        g.check(g.sha(ROOT/path) == digest, 'Prior raw evidence changed: '+path)
    return spec, commit


def collect():
    spec, commit = load_spec()
    public, data = ROOT/spec['output'], ROOT/spec['data_output']
    public.mkdir(exist_ok=False)
    data.mkdir(parents=True, exist_ok=False)
    raw = data/'http'; raw.mkdir()
    directory = data/'catalogs'; directory.mkdir()
    http = g.PilotHTTP(raw, spec['maximum_requests'])
    # These four exact-source URLs were fixed from the existing complete v60 directories.
    continuations = []
    for row in spec['continuation_documents']:
        result = dict(row, source_reviewed=False)
        if http.stopped:
            result['error'] = 'UNATTEMPTED_AFTER_SOURCE_STOP'
        else:
            try:
                body, receipt = http.request('GET', row['url'])
                result['receipt'] = receipt
                g.check(body.startswith(b'%PDF-'), 'Continuation source is not PDF')
                pages = [dict(page=i+1, text=p.extract_text() or '') for i, p in enumerate(PdfReader(io.BytesIO(body)).pages)]
                path = raw/(row['announcement_id']+'.pages.json'); g.write_json(path, pages)
                result.update(pages_file=str(path.relative_to(ROOT)), pages_sha256=g.sha(path), pages=len(pages))
            except Exception as exc:
                result['error'] = type(exc).__name__+': '+str(exc)[:500]
                http.stopped = http.stopped or result['error']
        continuations.append(result)
        print('CONTINUATION', row['symbol'], row['announcement_id'], result.get('error', 'PDF_PARSED'), flush=True)
    g.write_json(public/'continuation_documents.json', continuations)
    tasks = list(csv.DictReader((ROOT/spec['remaining_dates']).open()))
    queries = merged_queries(tasks)
    g.check(queries == spec['queries'], 'Full unresolved-date scope changed')
    previous = json.loads((ROOT/spec['prior_catalogs']).read_text())
    orgs = {r['code']: r['orgId'] for r in json.loads((ROOT/spec['stock_map']).read_text())['stockList']}
    manifest, candidates = [], {}
    for index, task in enumerate(queries):
        result = dict(**task, directory_complete=False, total=None, rows=[], pages=[], aliases=[])
        cached = [c for c in previous if c['symbol'] == task['symbol'] and c['query_start'] == task['query_start']
                  and c['query_end'] == task['query_end'] and c['directory_complete']]
        if cached:
            g.check(len(cached) == 1, 'Ambiguous cached complete directory')
            result.update(total=cached[0]['total'], rows=cached[0]['rows'], pages=cached[0]['pages'],
                          directory_complete=True, scope='EXACT_CACHED_V60_WINDOW')
        elif http.stopped:
            result['error'] = 'UNATTEMPTED_AFTER_SOURCE_STOP'
        else:
            try:
                seen, total, raw_count = {}, None, 0
                for number in range(1, spec['max_pages_per_query']+1):
                    form = dict(pageNum=str(number), pageSize='30', column='szse', tabName='fulltext', plate='',
                                stock=task['symbol'][2:]+','+orgs[task['symbol'][2:]], searchkey='', secid='',
                                category='', trade='', seDate=task['query_start']+'~'+task['query_end'],
                                sortName='time', sortType='asc', isHLtitle='true')
                    body, receipt = http.request('POST', spec['endpoint'], form)
                    result['pages'].append(receipt)
                    total, rows, aliases, count = append_page(json.loads(body), task, number, total, seen)
                    raw_count += count
                    result['rows'].extend(rows); result['aliases'].extend(aliases); result['total'] = total
                    if raw_count == total:
                        result['directory_complete'] = True
                        break
                g.check(result['directory_complete'], 'Pagination budget reached before complete directory')
                g.check(len(result['rows'])+len(result['aliases']) == total, 'Directory alias denominator mismatch')
                result['scope'] = 'NEW_COMPLETE_DIRECTORY'
            except Exception as exc:
                result['error'] = type(exc).__name__+': '+str(exc)[:500]
                http.stopped = http.stopped or result['error']
        path = directory/f'{index:03d}.json'; g.write_json(path, result)
        manifest.append(dict(index=index, **task, directory_complete=result['directory_complete'],
                             total=result['total'], unique_rows=len(result['rows']), aliases=len(result['aliases']),
                             scope=result.get('scope'), error=result.get('error'),
                             file=str(path.relative_to(ROOT)), sha256=g.sha(path)))
        for row in result['rows']:
            if not any(word in row['title'] for word in MARKERS):
                continue
            key = (row['symbol'], row['announcement_id'])
            record = candidates.setdefault(key, dict(symbol=row['symbol'], announcement_id=row['announcement_id'],
                         published_date=row['published_date'], title=row['title'], url=row['url'],
                         query_indices=[], associated_exact_dates=[], full_directory=True))
            g.check(all(record[k] == row[k] for k in ('published_date', 'title', 'url')), 'Cross-window source conflict')
            record['query_indices'].append(index)
            record['associated_exact_dates'].extend(task['exact_dates'])
            record['full_directory'] &= result['directory_complete']
        if (index+1) % 10 == 0 or index+1 == len(queries):
            print('CATALOG', index+1, '/', len(queries), 'complete', sum(m['directory_complete'] for m in manifest),
                  'requests', http.calls, 'stop', http.stopped, flush=True)
    g.write_json(public/'directory_manifest.json', manifest)
    headers = ['symbol', 'announcement_id', 'published_date', 'title', 'url', 'query_indices', 'associated_exact_dates', 'full_directory']
    with (public/'candidate_documents.csv').open('x', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=headers, lineterminator='\n'); writer.writeheader()
        for row in sorted(candidates.values(), key=lambda r: (r['published_date'], r['symbol'], r['announcement_id'])):
            writer.writerow(dict(row, query_indices='|'.join(map(str, sorted(set(row['query_indices'])))),
                                  associated_exact_dates='|'.join(sorted(set(row['associated_exact_dates'])))))
    summary = dict(phase='v61-all-remaining-exact-date-directories', registration_commit=commit,
                   collected_at=datetime.now(timezone.utc).isoformat(), exact_dates=len(tasks), queries=len(queries),
                   complete_directories=sum(m['directory_complete'] for m in manifest),
                   cached_directories=sum(m['scope'] == 'EXACT_CACHED_V60_WINDOW' for m in manifest),
                   requests=http.calls, source_stop=http.stopped, candidate_document_count=len(candidates),
                   continuation_pdfs_parsed=sum('pages_file' in d for d in continuations),
                   directory_status_counts=dict(Counter(m['scope'] or m['error'] for m in manifest)),
                   titles_are_not_status_verification=True, new_quotes=0, new_account_replay=False,
                   qualified_win_rate=None, whole_history_net_metrics=None, status='PAPER_ONLY_BLOCKED')
    g.write_json(public/'collection_summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    collect()
