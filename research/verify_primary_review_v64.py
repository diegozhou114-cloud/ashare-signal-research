"""Independently audit sealed manual evidence and complete execution constraints.

No publisher imports, market requests, price inference, or account replay.
"""
from collections import Counter
import csv
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
CONFIRMED = {'PRIMARY_ANNOUNCED_SUSPENSION_EXACT_DATE',
             'PRIMARY_CONTINUATION_CONFIRMED_THROUGH_DATE',
             'PRIMARY_REVIEWED_BOUNDED_SUSPENSION'}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def rows(path):
    with (ROOT/path).open() as f:
        return list(csv.DictReader(f))


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    require(bool(commit), 'Unsealed file: '+path)
    require((ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT),
            'Changed sealed file: '+path)
    return commit


def compact(text):
    return ''.join(text.split())


def boundary(quote, day, action):
    parsed = date.fromisoformat(day)
    dates = {(int(y), int(m), int(d)) for y, m, d in re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日', compact(quote))}
    require((parsed.year, parsed.month, parsed.day) in dates or day in compact(quote), 'Boundary date mismatch')
    require(action in quote and not re.search('预计|力争|争取|不晚于|最迟', quote), 'Unconfirmed boundary')


def check_tables(review, original_inventory, original_legs, inventory, legs, providers):
    require(len(inventory) == len(original_inventory), 'Date denominator changed')
    require(len(legs) == len(original_legs), 'Leg denominator changed')
    by_date = {(r['symbol'], r['exact_date']): r for r in review['reviewed_dates']}
    states = {}
    for old, new in zip(original_inventory, inventory):
        require(all(new.get(k) == v for k, v in old.items()), 'Original inventory field changed')
        key = old['symbol'], old['exact_date']
        reviewed = by_date.get(key)
        claims = reviewed['claims'] if reviewed else []
        state = old['current_evidence_state']
        if claims:
            require(state not in CONFIRMED, 'Prior evidence replaced')
            require(providers[key]['provider_status'] in ('PROVIDER_REPORTED_NO_TRADE', 'EXACT_PROVIDER_STATUS_ROW_ABSENT'),
                    'Provider conflict')
            state = 'PRIMARY_REVIEWED_BOUNDED_SUSPENSION'
        expected = dict(reviewed_primary_state=state,
                        review_progress='NOT_REVIEWED' if reviewed is None else 'BOUNDED_PROOF' if claims else 'REVIEWED_NO_EXACT_DATE_PROOF',
                        new_claim_ids='|'.join(c['claim_id'] for c in claims),
                        usable_for_original_signal='False', fills_created='False')
        require(set(new) == set(old) | set(expected), 'Unexpected inventory fields')
        require(all(new[k] == v for k, v in expected.items()), 'Incorrect inventory annotation')
        require(key not in states, 'Duplicate date')
        states[key] = state
    actions = Counter()
    for old, new in zip(original_legs, legs):
        require(all(new.get(k) == v for k, v in old.items()), 'Original leg field changed')
        missing = old['leg_status'].startswith('EXACT_BAR_MISSING_')
        state = states.get((old['symbol'], old['exact_benchmark_date'])) if missing else None
        action = 'ORIGINAL_LEG_STATE_RETAINED' if state is None else 'SOURCE_UNRESOLVED'
        if state in CONFIRMED:
            action = {'entry': 'REJECT_ENTRY_NO_FILL',
                      'exit': 'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'}[old['leg']]
        expected = dict(reviewed_primary_state=state or 'ORIGINAL_LEG_STATE_RETAINED',
                        required_execution_constraint=action, fills_created='False', selection_changed='False')
        require(set(new) == set(old) | set(expected), 'Unexpected leg fields')
        require(all(new[k] == v for k, v in expected.items()), 'Incorrect execution constraint')
        actions[action] += 1
    return Counter(states.values()), actions


def audit(contract_path):
    contract_commit = sealed(contract_path)
    contract = read(contract_path)
    for path, expected in contract['sha256'].items():
        sealed(path)
        require(digest(ROOT/path) == expected, 'Changed audit input: '+path)
    spec = read(contract['registration'])
    registration_commit = sealed(contract['registration'])
    review = read(contract['review'])
    review_commit = sealed(contract['review'])
    for path, expected in spec['input_sha256'].items():
        require(digest(ROOT/path) == expected, 'Changed registered input: '+path)
    tasks = [(r['symbol'], r['exact_date']) for r in spec['tasks']]
    reviewed = review['reviewed_dates']
    require(0 < len(reviewed) <= len(tasks) == 316, 'Invalid registered scope')
    require([(r['symbol'], r['exact_date']) for r in reviewed] == tasks[:len(reviewed)], 'Review is not chronological prefix')
    require(digest(ROOT/review['candidate_packet_file']) == review['candidate_packet_sha256'], 'Changed candidate packet')
    documents = {}
    for entry in read(spec['documents']):
        require(digest(ROOT/entry['file']) == entry['sha256'], 'Changed acquisition checkpoint')
        doc = read(entry['file'])
        require(doc['announcement_id'] not in documents, 'Duplicate document')
        documents[doc['announcement_id']] = doc
    visuals = {(v['announcement_id'], v['page']): v for v in review['visual_reviews']}
    require(len(visuals) == len(review['visual_reviews']), 'Duplicate reviewed page')
    pages, independent_text, used_visuals = {}, {}, set()

    def proof(p, symbol):
        doc = documents[p['announcement_id']]
        require(doc['symbol'] == symbol and doc['source_status'] == 'PDF_TEXT_EXTRACTED_NOT_REVIEWED', 'Wrong source issuer/status')
        if doc['announcement_id'] not in pages:
            for path_key, hash_key in [('source_file', 'source_sha256'), ('pages_file', 'pages_sha256')]:
                require(digest(ROOT/doc[path_key]) == doc[hash_key], 'Changed raw evidence')
            pages[doc['announcement_id']] = read(doc['pages_file'])
        require(type(p['page']) is int and 1 <= p['page'] <= len(pages[doc['announcement_id']]), 'Invalid proof page')
        page_key = p['announcement_id'], p['page']
        page = pages[doc['announcement_id']][p['page']-1]
        require(page['page'] == p['page'], 'Wrong extraction page')
        require(type(p['start']) is int and type(p['end']) is int and 0 <= p['start'] < p['end'] <= len(page['text']), 'Invalid span')
        require(page['text'][p['start']:p['end']] == p['quote'], 'Quote changed')
        if page_key not in independent_text:
            reader = PdfReader(str(ROOT/doc['source_file']))
            independent_text[page_key] = compact(reader.pages[p['page']-1].extract_text() or '')
        require(compact(p['quote']) in independent_text[page_key], 'Quote absent from independent PDF extraction')
        v = visuals[page_key]
        require(p['visually_reviewed'] is v['visually_reviewed'] is True, 'Page not visually reviewed')
        require(p['visual_file'] == v['visual_file'] and p['visual_sha256'] == v['visual_sha256'], 'Image ledger mismatch')
        require(v['source_file'] == doc['source_file'] and v['source_sha256'] == doc['source_sha256'], 'Image source mismatch')
        require(digest(ROOT/v['visual_file']) == v['visual_sha256'], 'Reviewed image changed')
        require(p['published_date'] == doc['published_date'] and p['source_url'] == doc['url'], 'Citation metadata changed')
        used_visuals.add(page_key)
        return p['quote']

    claim_ids = set()
    for r in reviewed:
        require(bool(r['review_note']), 'Missing review outcome')
        for c in r['claims']:
            require(c['claim_id'] not in claim_ids, 'Duplicate claim ID')
            claim_ids.add(c['claim_id'])
            require(c['reviewed_as_affirmative_issuer_state'] is True, 'Unreviewed semantic claim')
            require(c['original_signal_pit_available'] is c['actual_resumption_execution_verified'] is False, 'Unproved availability/execution')
            start, end, target = map(date.fromisoformat, (c['start_date'], c['end_date'], r['exact_date']))
            require(start <= end, 'Reversed interval')
            require(c['end_kind'] in ('RESUMPTION_EXCLUSIVE', 'CONFIRMED_THROUGH_INCLUSIVE'), 'Unknown bound')
            require(start <= target and (target < end if c['end_kind'] == 'RESUMPTION_EXCLUSIVE' else target <= end), 'Target outside evidence')
            require(r['symbol'][2:] in compact(proof(c['issuer_evidence'], r['symbol'])), 'Issuer code missing')
            boundary(proof(c['start_evidence'], r['symbol']), c['start_date'], '停牌')
            boundary(proof(c['end_evidence'], r['symbol']), c['end_date'],
                     '复牌' if c['end_kind'] == 'RESUMPTION_EXCLUSIVE' else '停牌')
    require(used_visuals == set(visuals), 'Unused or missing visual review ledger')
    # Bind each reviewed image to its source PDF and exact page, independently of the publisher.
    with tempfile.TemporaryDirectory(prefix='asr-v64-render-audit-') as temp:
        for i, key in enumerate(sorted(visuals)):
            v = visuals[key]
            prefix = str(Path(temp)/str(i))
            subprocess.run(['pdftoppm', '-f', str(key[1]), '-l', str(key[1]), '-singlefile',
                            '-scale-to', '1500', '-png', str(ROOT/v['source_file']), prefix], check=True, capture_output=True)
            require(digest(prefix+'.png') == v['visual_sha256'], 'PDF/image binding failed')
    out = contract['output']
    result_commits = [sealed(out+'/'+name) for name in ('summary.json', 'exact_date_inventory.csv', 'execution_constraints.csv')]
    require(len(set(result_commits)) == 1, 'Results not sealed together')
    result_commit = result_commits[0]
    for ancestor in (contract_commit, registration_commit, review_commit):
        require(ancestor != result_commit and subprocess.run(['git', 'merge-base', '--is-ancestor', ancestor, result_commit], cwd=ROOT).returncode == 0,
                'Publication preceded frozen contract/review')
    inventory, legs = rows(out+'/exact_date_inventory.csv'), rows(out+'/execution_constraints.csv')
    old_inventory, old_legs = rows(spec['inventory']), rows(spec['legs'])
    require(len(old_inventory) == 327 and len(old_legs) == 860, 'Original denominator mismatch')
    providers = {(r['symbol'], r['exact_date']): r for r in rows(spec['provider_comparison'])}
    state_counts, actions = check_tables(review, old_inventory, old_legs, inventory, legs, providers)
    summary = read(out+'/summary.json')
    expected_summary = dict(status='PAPER_ONLY_BLOCKED', registration_commit=registration_commit, review_commit=review_commit,
        original_exact_dates=327, registered_unresolved_dates=316, reviewed_dates=len(reviewed), unreviewed_dates=316-len(reviewed),
        newly_source_explained_dates=sum(bool(r['claims']) for r in reviewed),
        reviewed_without_exact_date_proof=sum(not r['claims'] for r in reviewed), primary_state_counts=dict(state_counts),
        original_legs=860, constraint_counts=dict(actions), new_http_requests=0, new_quotes=0, new_fills=0,
        new_account_replays=0, model_changed=False, qualified_win_rate=None, whole_history_net_metrics=None)
    require(summary == expected_summary, 'Incorrect summary or invented metrics')
    changes = subprocess.check_output(['git', 'diff', '--name-status', spec['preserve_base_commit']], cwd=ROOT, text=True).splitlines()
    require(all(line.startswith('A\t') for line in changes), 'Prior tracked files changed')
    receipt = dict(status='PASS', audit_contract_commit=contract_commit, registration_commit=registration_commit,
        review_commit=review_commit, result_commit=result_commit, exact_date_rows_preserved=len(inventory), original_legs_preserved=len(legs),
        reviewed_dates=len(reviewed), new_primary_explained_dates=sum(bool(r['claims']) for r in reviewed),
        independent_pdf_quote_checks=sum(len(r['claims'])*3 for r in reviewed), independently_reextracted_pages=len(independent_text),
        independently_rerendered_pages=len(visuals), primary_explained_total=sum(state_counts[s] for s in CONFIRMED),
        primary_unresolved_total=sum(n for s, n in state_counts.items() if s not in CONFIRMED), constraint_counts=dict(actions),
        all_prior_tracked_files_preserved=True, new_quotes=0, new_fills=0, new_account_replays=0,
        qualified_win_rate=None, whole_history_net_metrics=None)
    with (ROOT/out/'verification.json').open('x') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2); f.write('\n')
    print(json.dumps(receipt, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    audit(sys.argv[1])
