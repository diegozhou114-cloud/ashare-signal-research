"""Merge audited historical state evidence without changing frozen rows or fills."""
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
UNKNOWN = {'UNKNOWN_EXACT_DATE_REASON', 'UNRESOLVED_OPEN_ENDED_START_ONLY'}
SUPPLEMENT = 'SUPPLEMENT_REVIEWED_BOUNDED_SUSPENSION'
OPEN_UNVERIFIED = 'SOURCE_DATE_EXPLAINED_OPEN_TIME_UNVERIFIED'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads((ROOT/path).read_text())


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    require(commit and (ROOT/path).read_bytes() == subprocess.check_output(
        ['git', 'show', commit+':'+path], cwd=ROOT), 'Unsealed or changed input: '+path)
    return commit


def csv_rows(path):
    with (ROOT/path).open() as handle:
        return list(csv.DictReader(handle))


def identity(row):
    return row['symbol'], row['exact_date']


def closed_source_gate(primary_spec, primary_review, primary_receipt,
                       supplement_spec, supplement_review, supplement_receipt):
    """A green partial review cannot stand in for either completed source queue."""
    require(len(primary_spec['tasks']) == 316 and
            list(map(identity, primary_review['reviewed_dates'])) == list(map(identity, primary_spec['tasks'])),
            'Original source review is incomplete or reordered')
    require(primary_receipt['status'] == 'PASS' and primary_receipt['reviewed_dates'] == 316 and
            primary_receipt['exact_date_rows_preserved'] == 327 and primary_receipt['original_legs_preserved'] == 860,
            'Missing completed original source audit')
    require(primary_receipt['independently_rerendered_pages'] ==
            primary_receipt['independently_reextracted_pages'] == len(primary_review['visual_reviews']),
            'Original adopted-page audit scope mismatch')
    require(len(supplement_spec['tasks']) == 47 and
            list(map(identity, supplement_review['reviewed_dates'])) == list(map(identity, supplement_spec['tasks'])),
            'Supplemental source review is incomplete or reordered')
    require(supplement_receipt['status'] == 'PASS_SEPARATE_SUPPLEMENTAL_EVIDENCE_NOT_MERGED' and
            supplement_receipt['reviewed_dates'] == 47 and supplement_receipt['remaining_review_dates'] == 0 and
            supplement_receipt['acquired_source_documents_preserved'] == 243 and
            supplement_receipt['frozen_v64_state_changes'] == 0,
            'Missing separate completed supplemental source audit')
    require(supplement_receipt['independently_rerendered_pages'] ==
            supplement_receipt['independently_reextracted_pages'] == len(supplement_review['visual_reviews']),
            'Supplemental adopted-page audit scope mismatch')
    for receipt in (primary_receipt, supplement_receipt):
        require(receipt['new_fills'] == receipt['new_account_replays'] == 0 and
                receipt['qualified_win_rate'] is receipt['whole_history_net_metrics'] is None,
                'Source receipt contains invented fills or performance')


def opening_suspension_proven(claim, target):
    start, end, day = map(date.fromisoformat, (claim['start_date'], claim['end_date'], target))
    kind = claim['end_kind']
    require(kind in ('RESUMPTION_EXCLUSIVE', 'CONFIRMED_THROUGH_INCLUSIVE'), 'Unknown boundary kind')
    require(start <= day and (day < end if kind == 'RESUMPTION_EXCLUSIVE' else day <= end),
            'Target outside audited suspension interval')
    require(claim['start_precision'] in ('OPEN', 'DATE_ONLY'), 'Unregistered start precision')
    if day > start:
        return True
    text = ''.join(''.join(p['quote'] for p in claim['start_evidence']).split())
    if re.search(r'下午|午间|盘中|\d{1,2}[:：]\d{2}|\d{1,2}时', text):
        return False
    if claim['start_precision'] == 'OPEN':
        return bool(re.search(r'开市(?:时)?起', text))
    return bool(re.search(r'停牌(?:1|一)天|停牌(?:1|一)个交易日|全天停牌', text))


def merge_records(inventory, legs, supplemental_rows, providers):
    """Append merged fields; retain all original fields, rows and unknown cases."""
    originals = {identity(row): row for row in inventory}
    supplements = {identity(row): row for row in supplemental_rows}
    require(len(originals) == len(inventory) and len(supplements) == len(supplemental_rows), 'Duplicate exact date')
    require(set(supplements) <= set(originals), 'Supplement introduced an unregistered exact date')
    decisions, claim_ids = {}, set()
    for key, row in supplements.items():
        require(originals[key]['review_progress'] != 'NOT_REVIEWED', 'Original date review not closed')
        require(len(row['claims']) <= 1, 'Multiple claims require explicit adjudication')
        if not row['claims']:
            continue
        require(originals[key]['reviewed_primary_state'] in UNKNOWN, 'Supplement cannot replace this original evidence state')
        require(providers[key]['provider_status'] in ('PROVIDER_REPORTED_NO_TRADE', 'EXACT_PROVIDER_STATUS_ROW_ABSENT'),
                'Conflicting provider evidence requires adjudication')
        claim = row['claims'][0]
        require(claim['claim_id'] not in claim_ids, 'Duplicate supplemental claim ID')
        claim_ids.add(claim['claim_id'])
        require(claim['reviewed_as_affirmative_issuer_state'] is True and
                claim['original_signal_pit_available'] is claim['actual_resumption_execution_verified'] is False,
                'Invented PIT or execution availability')
        decisions[key] = (claim['claim_id'], opening_suspension_proven(claim, key[1]))
    merged_dates = []
    for row in inventory:
        key = identity(row)
        require(row['fills_created'] == row['usable_for_original_signal'] == 'False', 'Original fill/PIT flags changed')
        claim_id, open_proven = decisions.get(key, ('', False))
        merged_dates.append(dict(row, merged_primary_state=SUPPLEMENT if claim_id else row['reviewed_primary_state'],
            supplemental_claim_ids=claim_id, supplemental_open_suspension_proven=open_proven,
            supplemental_review_note=supplements[key]['review_note'] if key in supplements else ''))
    merged_legs = []
    for row in legs:
        require(row['fills_created'] == row['selection_changed'] == 'False', 'Original fill/selection flags changed')
        key = row['symbol'], row['exact_benchmark_date']
        claim_id, open_proven = decisions.get(key, ('', False))
        constraint, state = row['required_execution_constraint'], row['reviewed_primary_state']
        if claim_id:
            require(row['leg_status'].startswith('EXACT_BAR_MISSING_') and constraint == 'SOURCE_UNRESOLVED',
                    'Supplement conflicts with an existing quote or execution constraint')
            require(row['leg'] in ('entry', 'exit'), 'Unknown order leg')
            state = SUPPLEMENT
            constraint = (('REJECT_ENTRY_NO_FILL' if row['leg'] == 'entry' else
                           'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION') if open_proven else OPEN_UNVERIFIED)
        merged_legs.append(dict(row, merged_primary_state=state, merged_required_execution_constraint=constraint,
                               supplemental_claim_ids=claim_id, supplemental_open_suspension_proven=open_proven))
    return merged_dates, merged_legs


def publish(contract_path):
    contract_commit = sealed(contract_path)
    contract = read(contract_path)
    for path, digest in contract['input_sha256'].items():
        sealed(path)
        require(sha(path) == digest, 'Changed merge contract input: '+path)
    policy = read(contract['policy'])
    for path, digest in policy['input_sha256'].items():
        sealed(path)
        require(sha(path) == digest, 'Changed policy input: '+path)
    for key, path in policy['required_contract_paths'].items():
        require(contract[key] == path and path in contract['input_sha256'], 'Missing or substituted contract input: '+key)
    primary_spec, primary_review, primary_receipt, supplement_spec, supplement_review, supplement_receipt = [
        read(contract[k]) for k in ('primary_registration', 'primary_review', 'primary_receipt',
                                  'supplement_registration', 'supplement_review', 'supplement_receipt')]
    closed_source_gate(primary_spec, primary_review, primary_receipt,
                       supplement_spec, supplement_review, supplement_receipt)
    require(primary_receipt['review_commit'] == sealed(contract['primary_review']) and
            supplement_receipt['review_commit'] == sealed(contract['supplement_review']), 'Source audit/review seal mismatch')
    for receipt in (primary_receipt, supplement_receipt):
        require(receipt['all_prior_tracked_files_preserved'] is True, 'Source preservation gate missing')
    for path, digest in supplement_receipt['input_sha256'].items():
        sealed(path)
        require(sha(path) == digest, 'Changed audited supplemental input: '+path)
    original_contract = read(contract['primary_audit_contract'])
    require(primary_receipt['audit_contract_commit'] == sealed(contract['primary_audit_contract']), 'Wrong primary audit contract')
    for path, digest in original_contract['sha256'].items():
        require(sha(path) == digest, 'Changed original audited source input: '+path)
    for path, digest in primary_spec['input_sha256'].items():
        require(sha(path) == digest, 'Changed original registered source: '+path)
    for visual in primary_review['visual_reviews'] + supplement_review['visual_reviews']:
        require(sha(visual['source_file']) == visual['source_sha256'] and
                sha(visual['visual_file']) == visual['visual_sha256'], 'Changed previously audited PDF/image bytes')
    tests = read(contract['test_receipt'])
    require(tests['status'] == 'PASS' and tests['exit_code'] == 0, 'Merge tests have not passed')
    for path, digest in tests['implementation_sha256'].items():
        require(sha(path) == digest, 'Changed tested merge source: '+path)
    inventory, legs = [csv_rows(contract[k]) for k in ('primary_inventory', 'primary_legs')]
    require(len(inventory) == 327 and len(legs) == 860, 'Original sample denominator changed')
    for key in ('primary_inventory', 'primary_legs', 'primary_summary'):
        path = contract[key]
        require((ROOT/path).read_bytes() == subprocess.check_output(
            ['git', 'show', primary_receipt['result_commit']+':'+path], cwd=ROOT), 'Primary result commit mismatch')
    require(read(contract['primary_summary'])['unreviewed_dates'] == 0, 'Original publication is incomplete')
    providers = {identity(row): row for row in csv_rows(primary_spec['provider_comparison'])}
    dates, merged_legs = merge_records(inventory, legs, supplement_review['reviewed_dates'], providers)
    actual_unproven = [dict(symbol=row['symbol'], exact_date=row['exact_date']) for row in dates
                       if row['supplemental_claim_ids'] and not row['supplemental_open_suspension_proven']]
    require(actual_unproven == policy['date_proven_open_unverified'], 'Opening precision differs from preregistered review')
    require(all(line.startswith('A\t') for line in subprocess.check_output(
        ['git', 'diff', '--name-status', policy['preserve_base_commit']], cwd=ROOT, text=True).splitlines()),
        'A prior tracked file changed')
    require(sha('research/macos_sim_probe.swift') == policy['unrelated_swift_sha256'], 'Unrelated Swift changed')
    out = ROOT/contract['output']
    out.mkdir(parents=True, exist_ok=False)
    for name, records in [('exact_date_inventory.csv', dates), ('execution_constraints.csv', merged_legs)]:
        with (out/name).open('x', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(records[0]), lineterminator='\n')
            writer.writeheader(); writer.writerows(records)
    summary = dict(status='PAPER_ONLY_BLOCKED', merge_contract_commit=contract_commit,
        original_dates_preserved=327, original_legs_preserved=860, original_columns_preserved=True,
        primary_reviewed_dates=len(primary_review['reviewed_dates']), supplemental_reviewed_dates=len(supplement_review['reviewed_dates']),
        supplemental_dates_adopted=sum(bool(r['supplemental_claim_ids']) for r in dates),
        dates_with_unverified_open=len(actual_unproven),
        merged_state_counts=dict(Counter(r['merged_primary_state'] for r in dates)),
        merged_constraint_counts=dict(Counter(r['merged_required_execution_constraint'] for r in merged_legs)),
        new_http_requests=0, new_market_requests=0, new_fills=0, new_account_replays=0,
        original_signal_pit_backfilled=False, model_changed=False, qualified_win_rate=None, whole_history_net_metrics=None)
    with (out/'summary.json').open('x') as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    publish(sys.argv[1])
