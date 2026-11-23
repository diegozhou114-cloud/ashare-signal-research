"""Append bounded, manually reviewed primary evidence; never create fills or P&L."""
from collections import Counter
import csv
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
SPEC = 'research/asr_v64_primary_review.json'
CONFIRMED = {'PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE',
             'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE',
             'PRIMARY_REVIEWED_BOUNDED_SUSPENSION'}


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


def dated(quote, value):
    y, m, d = map(int, date.fromisoformat(value).isoformat().split('-'))
    text = re.sub(r'\s+', '', quote)
    return bool(re.search(fr'{y}年0?{m}月0?{d}日', text)) or value in text


def contains(day, claim):
    start, end = claim['start_date'], claim.get('end_date')
    if end is None:
        return False
    check(date.fromisoformat(start) <= date.fromisoformat(end), 'Reversed evidence interval')
    kind = claim['end_kind']
    check(kind in ('RESUMPTION_EXCLUSIVE', 'CONFIRMED_THROUGH_INCLUSIVE'), 'Unknown evidence bound')
    return start <= day < end if kind == 'RESUMPTION_EXCLUSIVE' else start <= day <= end


def checked_quote(proof, symbol, documents):
    doc = documents[proof['announcement_id']]
    check(doc['symbol'] == symbol and doc['source_status'] == 'PDF_TEXT_EXTRACTED_NOT_REVIEWED', 'Wrong or unavailable issuer document')
    check(sha(ROOT/doc['source_file']) == doc['source_sha256'] and
          sha(ROOT/doc['pages_file']) == doc['pages_sha256'], 'Primary source changed')
    pages = read(doc['pages_file'])
    check(type(proof['page']) is int and 1 <= proof['page'] <= len(pages), 'Invalid source page')
    text = pages[proof['page']-1]['text']
    check(type(proof['start']) is int and type(proof['end']) is int and
          0 <= proof['start'] < proof['end'] <= len(text), 'Invalid quote offsets')
    check(text[proof['start']:proof['end']] == proof['quote'], 'Changed source quote')
    check(proof['visually_reviewed'] is True, 'Missing visual review')
    check(sha(ROOT/proof['visual_file']) == proof['visual_sha256'], 'Reviewed image changed')
    return proof['quote']


def checked_claim(claim, symbol, day, documents):
    check(contains(day, claim), 'Claim does not cover this exact date')
    check(claim['reviewed_as_affirmative_issuer_state'] is True, 'Unreviewed issuer-state interpretation')
    for role in ('issuer', 'start', 'end'):
        quote = checked_quote(claim[role+'_evidence'], symbol, documents)
        if role == 'issuer':
            check(symbol[2:] in re.sub(r'\s+', '', quote), 'Issuer code absent from evidence')
        else:
            check(dated(quote, claim[role+'_date']), 'Bound date absent from evidence')
            check(not re.search('预计|力争|争取|不晚于|最迟', quote), 'Forecast is not a confirmed evidence bound')
            check('停牌' in quote if role == 'start' else
                  ('复牌' in quote if claim['end_kind'] == 'RESUMPTION_EXCLUSIVE' else '停牌' in quote),
                  'Wrong state action in boundary evidence')


def checked_spec():
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', SPEC], cwd=ROOT, text=True).strip()
    check(commit, 'Review scope must be committed first')
    for path in (SPEC, 'asr_primary_review_v64.py', 'test_primary_review_v64.py'):
        check((ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT), 'Changed registered review implementation')
    spec = read(SPEC)
    for path, digest in spec['input_sha256'].items():
        check(sha(ROOT/path) == digest, 'Changed registered review input: '+path)
    return spec, commit


def publish(review_path, output):
    spec, commit = checked_spec()
    review_commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', review_path], cwd=ROOT, text=True).strip()
    check(review_commit and (ROOT/review_path).read_bytes() == subprocess.check_output(
        ['git', 'show', review_commit+':'+review_path], cwd=ROOT), 'Manual review must be sealed before publication')
    review = read(review_path)
    reviewed = review['reviewed_dates']
    check(0 < len(reviewed) <= len(spec['tasks']), 'Invalid review count')
    check([(r['symbol'], r['exact_date']) for r in reviewed] ==
          [(r['symbol'], r['exact_date']) for r in spec['tasks'][:len(reviewed)]], 'Review skipped or reordered an unresolved date')
    documents = {}
    for entry in read(spec['documents']):
        check(sha(ROOT/entry['file']) == entry['sha256'], 'Acquisition checkpoint changed')
        doc = read(entry['file']); documents[doc['announcement_id']] = doc
    proofs = {}
    for row in reviewed:
        check(bool(row['review_note']), 'Missing unresolved-date explanation')
        check(len({c['claim_id'] for c in row['claims']}) == len(row['claims']), 'Duplicate claim')
        for claim in row['claims']:
            checked_claim(claim, row['symbol'], row['exact_date'], documents)
        proofs[(row['symbol'], row['exact_date'])] = row['claims']
    providers = {(r['symbol'], r['exact_date']): r for r in csv_rows(spec['provider_comparison'])}
    inventory = []
    for original in csv_rows(spec['inventory']):
        key = original['symbol'], original['exact_date']
        claims = proofs.get(key, [])
        state = original['current_evidence_state']
        if claims:
            check(state not in CONFIRMED, 'Prior confirmed evidence must not be replaced')
            check(providers[key]['provider_status'] in ('PROVIDER_REPORTED_NO_TRADE', 'EXACT_PROVIDER_STATUS_ROW_ABSENT'),
                  'Conflicting provider state requires explicit adjudication')
            state = 'PRIMARY_REVIEWED_BOUNDED_SUSPENSION'
        inventory.append(dict(original, reviewed_primary_state=state,
                              review_progress='NOT_REVIEWED' if key not in proofs else 'BOUNDED_PROOF' if claims else 'REVIEWED_NO_EXACT_DATE_PROOF',
                              new_claim_ids='|'.join(c['claim_id'] for c in claims),
                              usable_for_original_signal=False, fills_created=False))
    check(len(inventory) == 327, 'Original exact-date inventory changed')
    states = {(r['symbol'], r['exact_date']): r['reviewed_primary_state'] for r in inventory}
    legs = []
    for original in csv_rows(spec['legs']):
        state = states.get((original['symbol'], original['exact_benchmark_date'])) if original['leg_status'].startswith('EXACT_BAR_MISSING_') else None
        constraint = 'ORIGINAL_LEG_STATE_RETAINED' if state is None else 'SOURCE_UNRESOLVED'
        if state in CONFIRMED:
            constraint = 'REJECT_ENTRY_NO_FILL' if original['leg'] == 'entry' else 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'
        legs.append(dict(original, reviewed_primary_state=state or 'ORIGINAL_LEG_STATE_RETAINED',
                         required_execution_constraint=constraint, fills_created=False, selection_changed=False))
    check(len(legs) == 860, 'Original leg denominator changed')
    path = ROOT/output; path.mkdir(parents=True, exist_ok=False)
    for name, rows in (('exact_date_inventory.csv', inventory), ('execution_constraints.csv', legs)):
        with (path/name).open('x', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n'); writer.writeheader(); writer.writerows(rows)
    summary = dict(status='PAPER_ONLY_BLOCKED', registration_commit=commit, review_commit=review_commit,
                   original_exact_dates=327, registered_unresolved_dates=len(spec['tasks']), reviewed_dates=len(reviewed),
                   unreviewed_dates=len(spec['tasks'])-len(reviewed), newly_source_explained_dates=sum(bool(c) for c in proofs.values()),
                   reviewed_without_exact_date_proof=sum(not c for c in proofs.values()),
                   primary_state_counts=dict(Counter(r['reviewed_primary_state'] for r in inventory)),
                   original_legs=len(legs), constraint_counts=dict(Counter(r['required_execution_constraint'] for r in legs)),
                   new_http_requests=0, new_quotes=0, new_fills=0, new_account_replays=0, model_changed=False,
                   qualified_win_rate=None, whole_history_net_metrics=None)
    (path/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    publish(sys.argv[1], sys.argv[2])
