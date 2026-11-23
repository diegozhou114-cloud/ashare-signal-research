"""Audit separately registered supplemental evidence without changing frozen v64."""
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
REGISTRATION = 'research/asr_v66_supplement_review.json'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    require(commit and (ROOT/path).read_bytes() == subprocess.check_output(
        ['git', 'show', commit+':'+path], cwd=ROOT), 'Unsealed or changed file: '+path)
    return commit


def compact(text):
    return ''.join(text.split())


def joined_proof(parts, page_texts):
    """Only join actual adjacent page tails/heads of the same announcement."""
    require(isinstance(parts, list) and 1 <= len(parts) <= 2, 'Invalid evidence parts')
    for p in parts:
        require(type(p['page']) is int and p['page'] >= 1, 'Invalid page')
        text = page_texts[p['announcement_id'], p['page']]
        require(type(p['start']) is type(p['end']) is int and
                0 <= p['start'] < p['end'] <= len(text), 'Invalid quote offsets')
        require(text[p['start']:p['end']] == p['quote'], 'Changed quote')
    if len(parts) == 2:
        a, b = parts
        require(a['announcement_id'] == b['announcement_id'] and b['page'] == a['page']+1,
                'Cross-page evidence is not adjacent in the same PDF')
        require(not page_texts[a['announcement_id'], a['page']][a['end']:].strip() and
                not page_texts[b['announcement_id'], b['page']][:b['start']].strip(),
                'Cross-page evidence omitted intervening text')
    return ''.join(p['quote'] for p in parts)


def boundary(quote, day, action):
    value = date.fromisoformat(day)
    text = compact(quote)
    dates = {(int(y), int(m), int(d)) for y, m, d in re.findall(r'(\d{4})年(\d{1,2})月(\d{1,2})日', text)}
    require((value.year, value.month, value.day) in dates or day in text, 'Boundary date absent')
    require(action in text and not re.search('预计|力争|争取|不晚于|最迟|若|如果|拟于', text),
            'Forecast or conditional state boundary')


def interval(claim, target):
    start, end, day = map(date.fromisoformat, (claim['start_date'], claim['end_date'], target))
    require(start <= end, 'Reversed interval')
    kind = claim['end_kind']
    require(kind in ('RESUMPTION_EXCLUSIVE', 'CONFIRMED_THROUGH_INCLUSIVE'), 'Unknown bound')
    require(start <= day and (day < end if kind == 'RESUMPTION_EXCLUSIVE' else day <= end),
            'Target outside evidence interval')


def audit(contract_path):
    contract_commit = sealed(contract_path)
    contract = read(contract_path)
    for path, digest in contract['sha256'].items():
        sealed(path)
        require(sha(path) == digest, 'Changed contract input: '+path)
    registration_commit = sealed(REGISTRATION)
    spec = read(REGISTRATION)
    for path, digest in spec['input_sha256'].items():
        require(sha(path) == digest, 'Changed registered source: '+path)
    require(spec['source_request_capacity_remaining'] == 0 and spec['no_new_http_requests'], 'Source scope changed')
    review_commit = sealed(contract['review'])
    require(registration_commit != review_commit and subprocess.run(
        ['git', 'merge-base', '--is-ancestor', registration_commit, review_commit], cwd=ROOT).returncode == 0,
        'Review predates registration')
    review = read(contract['review'])
    reviewed = review['reviewed_dates']
    require(0 < len(reviewed) <= len(spec['tasks']) == 47, 'Invalid review scope')
    identity = lambda row: (int(row['original_registered_index']), row['symbol'], row['exact_date'])
    require(list(map(identity, reviewed)) == list(map(identity, spec['tasks'][:len(reviewed)])), 'Skipped or reordered date')
    if review.get('previous_review_file'):
        previous_path = review['previous_review_file']
        sealed(previous_path)
        require(sha(previous_path) == review['previous_review_sha256'], 'Changed previous review')
        previous = read(previous_path)
        require(reviewed[:len(previous['reviewed_dates'])] == previous['reviewed_dates'] and
                review['visual_reviews'][:len(previous['visual_reviews'])] == previous['visual_reviews'],
                'Changed prior supplemental evidence')
    documents = {}
    for entry in read(spec['source_manifest']):
        require(sha(entry['file']) == entry['sha256'] == spec['document_checkpoint_sha256'][entry['file']],
                'Changed acquisition checkpoint')
        doc = read(entry['file'])
        require(doc['announcement_id'] not in documents, 'Duplicate document')
        require(doc['source_status'] == 'PDF_TEXT_EXTRACTED_NOT_REVIEWED', 'Unavailable source')
        for path, digest in [('source_file', 'source_sha256'), ('pages_file', 'pages_sha256')]:
            require(sha(doc[path]) == doc[digest], 'Changed PDF or extraction')
        documents[doc['announcement_id']] = doc
    require(len(documents) == spec['source_documents'] == 243, 'Source denominator changed')
    visuals = {(v['announcement_id'], v['page']): v for v in review['visual_reviews']}
    require(len(visuals) == len(review['visual_reviews']), 'Duplicate visual page')
    page_texts, independent, used = {}, {}, set()
    spans = 0

    def evidence(parts, symbol, target):
        nonlocal spans
        for p in parts:
            key = p['announcement_id'], p['page']
            doc = documents[p['announcement_id']]
            meta = doc['original_pending_row']
            require(doc['symbol'] == symbol and target in meta['associated_exact_dates'].split('|'), 'Wrong issuer/date source')
            pages = read(doc['pages_file'])
            require(type(p['page']) is int and 1 <= p['page'] <= len(pages), 'Invalid PDF page')
            page_texts[key] = pages[p['page']-1]['text']
            if key not in independent:
                independent[key] = compact(PdfReader(ROOT/doc['source_file']).pages[p['page']-1].extract_text() or '')
            require(compact(p['quote']) and compact(p['quote']) in independent[key], 'Quote absent from independent PDF extraction')
            v = visuals[key]
            require(v['visually_reviewed'] is p['visually_reviewed'] is True, 'Missing actual visual review')
            require(v['source_file'] == doc['source_file'] and v['source_sha256'] == doc['source_sha256'], 'Image source mismatch')
            require(v['visual_file'] == p['visual_file'] and v['visual_sha256'] == p['visual_sha256'] == sha(v['visual_file']),
                    'Image ledger mismatch')
            require(p['published_date'] == meta['published_date'] and p['source_url'] == doc['url'], 'Changed citation metadata')
            used.add(key)
            spans += 1
        return joined_proof(parts, page_texts)

    claim_ids = set()
    for row in reviewed:
        require(row['review_note'], 'Missing outcome note')
        expected = [d['announcement_id'] for d in documents.values() if d['symbol'] == row['symbol'] and
                    row['exact_date'] in d['original_pending_row']['associated_exact_dates'].split('|')]
        require(row['candidate_documents'] == expected, 'Candidate documents dropped or reordered')
        for claim in row['claims']:
            require(claim['claim_id'] not in claim_ids, 'Duplicate claim')
            claim_ids.add(claim['claim_id'])
            require(claim['reviewed_as_affirmative_issuer_state'] is True and
                    claim['original_signal_pit_available'] is claim['actual_resumption_execution_verified'] is False,
                    'Unreviewed state or invented PIT/fill')
            interval(claim, row['exact_date'])
            issuer = evidence(claim['issuer_evidence'], row['symbol'], row['exact_date'])
            require(row['symbol'][2:] in compact(issuer), 'Issuer code missing')
            boundary(evidence(claim['start_evidence'], row['symbol'], row['exact_date']), claim['start_date'], '停牌')
            boundary(evidence(claim['end_evidence'], row['symbol'], row['exact_date']), claim['end_date'],
                     '复牌' if claim['end_kind'] == 'RESUMPTION_EXCLUSIVE' else '停牌')
    require(used == set(visuals), 'Unused or missing visual records')
    with tempfile.TemporaryDirectory(prefix='asr-v66-render-audit-') as temp:
        for i, key in enumerate(sorted(visuals)):
            v = visuals[key]
            prefix = str(Path(temp)/str(i))
            subprocess.run(['pdftoppm', '-f', str(key[1]), '-l', str(key[1]), '-singlefile', '-scale-to',
                            '1500', '-png', str(ROOT/v['source_file']), prefix], check=True, capture_output=True)
            require(hashlib.sha256(Path(prefix+'.png').read_bytes()).hexdigest() == v['visual_sha256'], 'PDF/image binding failed')
    require(all(line.startswith('A\t') for line in subprocess.check_output(
        ['git', 'diff', '--name-status', spec['preserve_base_commit']], cwd=ROOT, text=True).splitlines()),
        'Prior tracked files changed')
    require(sha('research/macos_sim_probe.swift') == 'e8e18b8080fee29c765e746fed4707d086ecb5498e781940ee12025e1ebcba6b',
            'Unrelated Swift file changed')
    result = dict(status='PASS_SEPARATE_SUPPLEMENTAL_EVIDENCE_NOT_MERGED', registration_commit=registration_commit,
                  audit_contract_commit=contract_commit, review_commit=review_commit, reviewed_dates=len(reviewed),
                  explained_supplemental_dates=sum(bool(r['claims']) for r in reviewed), remaining_review_dates=47-len(reviewed),
                  acquired_source_documents_preserved=len(documents), independently_reextracted_pages=len(independent),
                  independently_rerendered_pages=len(visuals), independent_quote_span_checks=spans,
                  adopted_documents=len({key[0] for key in used}), frozen_v64_state_changes=0,
                  no_new_http_requests=True, new_market_requests=0, new_fills=0, new_account_replays=0,
                  qualified_win_rate=None, whole_history_net_metrics=None, all_prior_tracked_files_preserved=True,
                  input_sha256=dict(contract['sha256'], **{contract_path: sha(contract_path)}))
    path = ROOT/contract['output']
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    audit(sys.argv[1])
