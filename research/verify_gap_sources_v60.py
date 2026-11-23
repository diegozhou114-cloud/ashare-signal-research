"""Independent source/denominator audit and evidence overlay; no prices or P&L."""
from collections import Counter
from copy import deepcopy
import csv
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = 'research/asr_v60_review_contract.json'


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def norm(text):
    return re.sub(r'\s+', '', text)


def verify_proof(proof, symbol, catalog):
    doc = catalog[proof['announcement_id']]
    check(doc['symbol'] == symbol, 'Proof security mismatch')
    for key in ('published_date', 'url', 'pages_file', 'pages_sha256'):
        check(proof[key] == doc[key], 'Proof catalog mismatch')
    check((proof['source_file'], proof['source_sha256']) == (doc['receipt']['file'], doc['receipt']['sha256']),
          'Proof primary file mismatch')
    for path, digest in ((proof['source_file'], proof['source_sha256']),
                         (proof['pages_file'], proof['pages_sha256']),
                         (proof['visual_file'], proof['visual_sha256'])):
        check(sha(ROOT/path) == digest, 'Proof source changed')
    pages = read(proof['pages_file'])
    check(1 <= proof['page'] <= len(pages), 'Proof page out of range')
    text = pages[proof['page']-1]['text']
    check(0 <= proof['start'] < proof['end'] <= len(text), 'Proof offsets invalid')
    check(text[proof['start']:proof['end']] == proof['quote'], 'Proof quote mismatch')
    check(proof['visually_reviewed'] is True, 'Missing explicit visual review')


def in_interval(symbol, day, interval):
    # An unknown end is not an infinite interval. The resumption session is excluded.
    return (interval.get('resume_date') is not None and symbol == interval['symbol'] and
            interval['start_date'] <= day < interval['resume_date'])


def audit():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', CONTRACT], cwd=ROOT, text=True).strip()
    check(commit, 'Review contract must be committed')
    contract = read(CONTRACT)
    for file in (CONTRACT, 'research/verify_gap_sources_v60.py', 'research/asr_v60_reviewed_suspension.json'):
        check((ROOT/file).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+file], cwd=ROOT),
              'Review/audit differs from freeze')
    for path, digest in contract['sha256'].items():
        check(sha(ROOT/path) == digest, 'Frozen source changed: '+path)
    old = read('research/asr_v60_preservation.json')['sha256']
    for path, digest in old.items():
        check(sha(ROOT/path) == digest, 'Prior result changed: '+path)
    spec = read('research/asr_v60_gap_sources.json')
    for path, digest in spec['inputs_sha256'].items():
        check(sha(ROOT/path) == digest, 'Original input changed: '+path)
    summary = read('reports_v3/asr_v60/collection_summary.json')
    catalogs = read('reports_v3/asr_v60/catalogs.json')
    docs = read('reports_v3/asr_v60/documents.json')
    metadata = [json.loads(p.read_text()) for p in sorted((ROOT/spec['raw_output']).glob('http*.json'))]
    check(len(metadata) == summary['requests'] <= spec['maximum_requests'], 'Request budget/count mismatch')
    check([r['index'] for r in metadata] == list(range(len(metadata))), 'Missing request receipt')
    for r in metadata:
        check(r.get('error') is None and r['status'] == 200, 'Unexpected HTTP failure')
        check(sha(ROOT/r['file']) == r['sha256'], 'HTTP body changed')
    post = [r for r in metadata if r['method'] == 'POST']
    get = [r for r in metadata if r['method'] == 'GET']
    check(len(get) == len(docs) == summary['distinct_pdfs_parsed'] <= spec['maximum_pdf_documents'],
          'PDF count mismatch')
    check(len(catalogs) == len(spec['pilot']), 'Pilot tasks dropped')
    seen_posts, associations = [], []
    for task, cat in zip(spec['pilot'], catalogs):
        check(all(task[k] == cat[k] for k in task), 'Pilot identity changed')
        check(cat['directory_complete'] is True, 'Incomplete directory')
        source_rows, totals = [], []
        for number, receipt in enumerate(cat['pages'], 1):
            seen_posts.append(receipt['index'])
            form = receipt['data']
            check(form['pageNum'] == str(number) and form['pageSize'] == '30', 'Page order/size mismatch')
            check(form['stock'].split(',')[0] == task['symbol'][2:], 'Query security changed')
            check(form['seDate'] == task['query_start']+'~'+task['query_end'] and form['searchkey'] == '',
                  'Query scope narrowed')
            page = read(receipt['file'])
            totals.append(page['totalAnnouncement'])
            batch = page['announcements'] or []
            check(len(batch) == min(30, max(0, totals[0]-(number-1)*30)), 'Truncated raw page')
            source_rows.extend(batch)
        check(len(set(totals)) == 1 and totals[0] == len(source_rows) == cat['total'] == len(cat['rows']),
              'Full-directory denominator mismatch')
        ids = [r['announcementId'] for r in source_rows]
        check(len(ids) == len(set(ids)), 'Repeated raw announcement ID')
        for raw, row in zip(source_rows, cat['rows']):
            day = datetime.fromtimestamp(raw['announcementTime']/1000, ZoneInfo('Asia/Shanghai')).date().isoformat()
            check(raw['secCode'] == task['symbol'][2:] and task['query_start'] <= day <= task['query_end'],
                  'Raw directory identity/date mismatch')
            check((raw['announcementId'], raw['announcementTitle'], day, raw['announcementTime']) ==
                  (row['announcement_id'], row['title'], row['published_date'], row['announcement_time_ms']),
                  'Published directory differs from raw')
            if re.search('停牌|复牌|恢复交易|更正|补充|修订', raw['announcementTitle']):
                associations.append((task['symbol'], task['exact_date'], raw['announcementId']))
    check(sorted(seen_posts) == sorted(r['index'] for r in post), 'Unregistered/missing directory request')
    check(sorted(associations) == sorted((d['symbol'], d['exact_date'], d['announcement_id']) for d in docs),
          'Selected PDF association dropped')
    docmap = {d['announcement_id']: d for d in docs}
    check(len(docmap) == len(docs), 'Unexpected duplicate PDF')
    for d in docs:
        check(sha(ROOT/d['receipt']['file']) == d['receipt']['sha256'], 'PDF changed')
        check((ROOT/d['receipt']['file']).read_bytes().startswith(b'%PDF-'), 'Non-PDF source')
        check(sha(ROOT/d['pages_file']) == d['pages_sha256'] and len(read(d['pages_file'])) == d['pages'],
              'PDF extraction changed')

    review = read('research/asr_v60_reviewed_suspension.json')
    for interval in review['intervals']:
        check(date.fromisoformat(interval['start_date']) < date.fromisoformat(interval['resume_date']), 'Invalid interval')
        for role in ('start', 'resume'):
            proof = interval[role+'_evidence']
            verify_proof(proof, interval['symbol'], docmap)
            y, m, d = map(int, interval['start_date' if role == 'start' else 'resume_date'].split('-'))
            clause = norm(proof['quote'])
            check(f'{y}年{m}月{d}日' in clause, 'Dated boundary absent from quote')
            check(('停牌' if role == 'start' else '复牌') in clause, 'Wrong boundary action')
    for record in review['open_ended_starts']:
        verify_proof(record['evidence'], record['symbol'], docmap)
        check(record['resume_date'] is None, 'Invented end for open suspension')
    for record in review['announced_risk_transitions']:
        verify_proof(record['evidence'], record['symbol'], docmap)
        y, m, d = map(int, record['effective_date'].split('-'))
        check(f'{y}年{m}月{d}日' in norm(record['evidence']['quote']), 'Risk date absent from quote')

    rows = list(csv.DictReader((ROOT/spec['queue']).open()))
    tasks = sorted(set((r['symbol'], r['exact_benchmark_date']) for r in rows if r['leg_status'].startswith('EXACT_BAR_MISSING_')))
    prior = read(spec['existing_review'])['intervals']
    inventory = []
    for symbol, day in tasks:
        matches = [(origin, i) for origin, source in [('PRIOR_REVIEW_V22', prior), ('NEW_REVIEW_V60', review['intervals'])]
                   for i in source if in_interval(symbol, day, i)]
        check(len(matches) <= 1, 'Conflicting/duplicate suspension coverage')
        pending = [s for s in review['open_ended_starts'] if s['symbol'] == symbol and s['exact_date'] == day]
        state = ('PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE' if matches else
                 'UNRESOLVED_OPEN_ENDED_START_ONLY' if pending else 'UNKNOWN_EXACT_DATE_REASON')
        inventory.append(dict(symbol=symbol, exact_date=day, evidence_state=state,
                              evidence_origin=matches[0][0] if matches else '',
                              interval_start=matches[0][1]['start_date'] if matches else '',
                              interval_resume_exclusive=matches[0][1]['resume_date'] if matches else '',
                              quote_available=False, qualified_trade=False))
    check(len(inventory) == spec['preexisting_observations']['exact_dates'] == 327, 'Missing exact dates dropped')
    by_key = {(r['symbol'], r['exact_date']): r for r in inventory}
    annotated = [dict(r, exact_date_evidence_state=by_key[(r['symbol'], r['exact_benchmark_date'])]['evidence_state']
                      if r['leg_status'].startswith('EXACT_BAR_MISSING_') else 'ORIGINAL_LEG_STATE_RETAINED') for r in rows]

    # Negative controls check the evidence boundary without modifying real sources.
    good = review['intervals'][0]
    check(not in_interval(good['symbol'], good['resume_date'], good), 'Resume-day negative control failed')
    check(not in_interval('different', good['start_date'], good), 'Security negative control failed')
    check(not in_interval(good['symbol'], good['start_date'], dict(good, resume_date=None)), 'Unknown-end control failed')
    changed = deepcopy(good['start_evidence']); changed['quote'] += 'x'
    try:
        verify_proof(changed, good['symbol'], docmap)
    except ValueError:
        pass
    else:
        raise ValueError('Tampered quote accepted')
    result = dict(status='PASS', phase='v60-evidence-overlay-only', audit_freeze_commit=commit,
                  checked_at=datetime.now(timezone.utc).isoformat(), preserved_prior_files=len(old),
                  source_requests=len(metadata), complete_pilot_directories=len(catalogs), parsed_pdfs=len(docs),
                  raw_announcements=sum(c['total'] for c in catalogs),
                  exact_date_tasks=len(inventory), missing_leg_associations=sum(r['leg_status'].startswith('EXACT_BAR_MISSING_') for r in rows),
                  exact_date_evidence_counts=dict(Counter(r['evidence_state'] for r in inventory)),
                  confirmed_exact_dates_by_origin=dict(Counter(r['evidence_origin'] for r in inventory if r['evidence_origin'])),
                  missing_leg_evidence_counts=dict(Counter(r['exact_date_evidence_state'] for r in annotated if r['leg_status'].startswith('EXACT_BAR_MISSING_'))),
                  reviewed_primary_first_pages=len(review['reviewed_document_ids']),
                  selected_pdfs_without_full_review=len(review['unreviewed_selected_document_ids']),
                  new_complete_announced_suspension_intervals=len(review['intervals']),
                  announced_risk_transitions=len(review['announced_risk_transitions']),
                  negative_controls=['resume_date_excluded', 'wrong_security_excluded', 'unknown_end_excluded', 'tampered_quote_rejected'],
                  new_prices=0, qualified_trades_added=0, new_account_replays=0,
                  qualified_win_rate=None, whole_history_net_metrics=None)
    out = ROOT/spec['output']
    exports = [('exact_date_inventory.csv', inventory), ('annotated_top20_legs.csv', annotated),
               ('remaining_exact_dates.csv', [r for r in inventory if r['evidence_state'] != 'PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE'])]
    check(all(not (out/name).exists() for name, _ in exports) and not (out/'verification.json').exists(), 'Output exists')
    for name, data in exports:
        with (out/name).open('x', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(data[0])); writer.writeheader(); writer.writerows(data)
    with (out/'verification.json').open('x') as f:
        json.dump(result, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    audit()
