"""Audit a sealed evidence merge against original rows and registered time decisions."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads((ROOT/path).read_text())


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def rows(path):
    with (ROOT/path).open() as handle:
        return list(csv.DictReader(handle))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    require(commit and (ROOT/path).read_bytes() == subprocess.check_output(
        ['git', 'show', commit+':'+path], cwd=ROOT), 'Unsealed input/result: '+path)
    return commit


def audit(contract_path):
    contract_commit = sealed(contract_path)
    contract = read(contract_path)
    for path, digest in contract['input_sha256'].items():
        sealed(path)
        require(sha(path) == digest, 'Changed registered input: '+path)
    policy = read(contract['policy'])
    for path, digest in policy['input_sha256'].items():
        sealed(path)
        require(sha(path) == digest, 'Changed policy source: '+path)
    require(subprocess.run(['git', 'merge-base', '--is-ancestor', sealed(contract['policy']), contract_commit],
                           cwd=ROOT).returncode == 0, 'Merge contract predates policy')
    for key, path in policy['required_contract_paths'].items():
        require(contract[key] == path and path in contract['input_sha256'], 'Substituted source path')
    original, supplement = read(contract['primary_review']), read(contract['supplement_review'])
    spec, supplement_spec = read(contract['primary_registration']), read(contract['supplement_registration'])
    key = lambda row: (row['symbol'], row['exact_date'])
    require(len(original['reviewed_dates']) == len(spec['tasks']) == 316 and
            list(map(key, original['reviewed_dates'])) == list(map(key, spec['tasks'])), 'Original review not closed')
    require(len(supplement['reviewed_dates']) == len(supplement_spec['tasks']) == 47 and
            list(map(key, supplement['reviewed_dates'])) == list(map(key, supplement_spec['tasks'])), 'Supplement review not closed')
    pr, sr = read(contract['primary_receipt']), read(contract['supplement_receipt'])
    require(pr['status'] == 'PASS' and pr['reviewed_dates'] == 316 and
            sr['status'] == 'PASS_SEPARATE_SUPPLEMENTAL_EVIDENCE_NOT_MERGED' and
            sr['reviewed_dates'] == 47 and sr['remaining_review_dates'] == 0, 'Incomplete source audit scope')
    require(pr['review_commit'] == sealed(contract['primary_review']) and
            sr['review_commit'] == sealed(contract['supplement_review']), 'Source receipt bound to another review')
    require(pr['audit_contract_commit'] == sealed(contract['primary_audit_contract']), 'Wrong original audit contract')
    for path, digest in read(contract['primary_audit_contract'])['sha256'].items():
        require(sha(path) == digest, 'Changed original audited input')
    for path, digest in sr['input_sha256'].items():
        sealed(path)
        require(sha(path) == digest, 'Changed supplemental audited input')
    for name in ('primary_inventory', 'primary_legs', 'primary_summary'):
        path = contract[name]
        require((ROOT/path).read_bytes() == subprocess.check_output(
            ['git', 'show', pr['result_commit']+':'+path], cwd=ROOT), 'Original result receipt/commit mismatch')
    out = Path(contract['output'])
    output_names = ['summary.json', 'exact_date_inventory.csv', 'execution_constraints.csv']
    commits = {sealed(str(out/name)) for name in output_names}
    require(len(commits) == 1, 'Results not sealed together')
    result_commit = commits.pop()
    require(result_commit != contract_commit and subprocess.run(
        ['git', 'merge-base', '--is-ancestor', contract_commit, result_commit], cwd=ROOT).returncode == 0,
        'Results predate merge contract')
    before_dates, before_legs = [rows(contract[k]) for k in ('primary_inventory', 'primary_legs')]
    after_dates, after_legs = [rows(out/name) for name in ('exact_date_inventory.csv', 'execution_constraints.csv')]
    require(len(before_dates) == len(after_dates) == 327 and len(before_legs) == len(after_legs) == 860,
            'Original denominator changed')
    for originals, merged, extra in [
        (before_dates, after_dates, ['merged_primary_state', 'supplemental_claim_ids',
                                    'supplemental_open_suspension_proven', 'supplemental_review_note']),
        (before_legs, after_legs, ['merged_primary_state', 'merged_required_execution_constraint',
                                  'supplemental_claim_ids', 'supplemental_open_suspension_proven'])]:
        require(list(merged[0]) == list(originals[0])+extra, 'Unexpected added/removed columns')
        for old, new in zip(originals, merged):
            require({name:new[name] for name in old} == old, 'Original field or row order changed')
    reviewed = {key(row):row for row in supplement['reviewed_dates']}
    claims = {key(row):row['claims'][0] for row in supplement['reviewed_dates'] if row['claims']}
    unproven = {(r['symbol'],r['exact_date']) for r in policy['date_proven_open_unverified']}
    require(unproven <= set(claims), 'Registered time exception lacks a state claim')
    changed_dates = 0
    for old, new in zip(before_dates, after_dates):
        k = key(old)
        expected_state = 'SUPPLEMENT_REVIEWED_BOUNDED_SUSPENSION' if k in claims else old['reviewed_primary_state']
        require(new['merged_primary_state'] == expected_state, 'Wrong merged date state')
        require(new['supplemental_claim_ids'] == (claims[k]['claim_id'] if k in claims else ''), 'Wrong claim mapping')
        require(new['supplemental_open_suspension_proven'] == str(k in claims and k not in unproven), 'Time precision changed')
        require(new['supplemental_review_note'] == (reviewed[k]['review_note'] if k in reviewed else ''), 'Unknown outcome/note dropped')
        if k in claims:
            require(old['reviewed_primary_state'] in ('UNKNOWN_EXACT_DATE_REASON', 'UNRESOLVED_OPEN_ENDED_START_ONLY'),
                    'Existing confirmed date replaced')
            changed_dates += 1
    mapped_legs = 0
    for old, new in zip(before_legs, after_legs):
        k = old['symbol'], old['exact_benchmark_date']
        constraint, state = old['required_execution_constraint'], old['reviewed_primary_state']
        if k in claims:
            require(constraint == 'SOURCE_UNRESOLVED' and old['leg_status'].startswith('EXACT_BAR_MISSING_'),
                    'Quote/constraint conflict ignored')
            state = 'SUPPLEMENT_REVIEWED_BOUNDED_SUSPENSION'
            constraint = ('SOURCE_DATE_EXPLAINED_OPEN_TIME_UNVERIFIED' if k in unproven else
                          {'entry':'REJECT_ENTRY_NO_FILL',
                           'exit':'RETRY_SUBSEQUENT_OPENS_WITHOUT_INVENTING_EXECUTION'}[old['leg']])
            mapped_legs += 1
        require(new['merged_primary_state'] == state and new['merged_required_execution_constraint'] == constraint,
                'Wrong leg constraint or invented fill')
        require(new['supplemental_claim_ids'] == (claims[k]['claim_id'] if k in claims else '') and
                new['supplemental_open_suspension_proven'] == str(k in claims and k not in unproven), 'Wrong leg source/time mapping')
        require(new['fills_created'] == new['selection_changed'] == 'False', 'Fill or selection changed')
    for path, digest in spec['input_sha256'].items():
        require(sha(path) == digest, 'Original registered source changed')
    source_documents = read(supplement_spec['source_manifest'])
    require(len(source_documents) == 243, 'Supplement source denominator changed')
    for item in source_documents:
        require(sha(item['file']) == item['sha256'] == supplement_spec['document_checkpoint_sha256'][item['file']],
                'Supplement checkpoint changed')
        doc = read(item['file'])
        require(sha(doc['source_file']) == doc['source_sha256'] and sha(doc['pages_file']) == doc['pages_sha256'],
                'Supplement source/extraction changed')
    visuals = original['visual_reviews']+supplement['visual_reviews']
    for visual in visuals:
        require(sha(visual['source_file']) == visual['source_sha256'] and
                sha(visual['visual_file']) == visual['visual_sha256'], 'Previously audited PDF/image changed')
    summary = read(out/'summary.json')
    require(summary['status'] == 'PAPER_ONLY_BLOCKED' and summary['merge_contract_commit'] == contract_commit and
            summary['merged_state_counts'] == dict(Counter(r['merged_primary_state'] for r in after_dates)) and
            summary['merged_constraint_counts'] == dict(Counter(r['merged_required_execution_constraint'] for r in after_legs)),
            'Summary does not match full output rows')
    require(summary['supplemental_dates_adopted'] == changed_dates and summary['dates_with_unverified_open'] == len(unproven) and
            summary['new_fills'] == summary['new_account_replays'] == 0 and
            summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None,
            'Source merge promoted to execution/performance')
    tests = read(contract['test_receipt'])
    require(tests['status'] == 'PASS' and tests['exit_code'] == 0, 'Missing merge test receipt')
    for path, digest in tests['implementation_sha256'].items():
        require(sha(path) == digest, 'Changed tested merge implementation')
    require(all(line.startswith('A\t') for line in subprocess.check_output(
        ['git', 'diff', '--name-status', policy['preserve_base_commit']], cwd=ROOT, text=True).splitlines()), 'Prior tracked file changed')
    require(sha('research/macos_sim_probe.swift') == policy['unrelated_swift_sha256'], 'Unrelated Swift changed')
    result = dict(status='PASS_EVIDENCE_MERGE_ONLY', merge_contract_commit=contract_commit, result_commit=result_commit,
        original_dates_preserved=327, original_legs_preserved=860, original_columns_and_row_order_preserved=True,
        supplemental_reviewed_dates=47, supplemental_dates_adopted=changed_dates, mapped_diagnostic_legs=mapped_legs,
        date_proven_open_unverified=len(unproven), source_checkpoints_and_pdf_text_hashes_rechecked=243,
        previously_audited_pdf_image_hash_pairs_rechecked=len(visuals), newly_rerendered_pages=0,
        original_source_audit_reused=contract['primary_receipt'], supplemental_source_audit_reused=contract['supplement_receipt'],
        new_http_requests=0, new_market_requests=0, new_fills=0, new_account_replays=0,
        qualified_win_rate=None, whole_history_net_metrics=None,
        output_sha256={name:sha(out/name) for name in output_names})
    with (ROOT/out/'verification.json').open('x') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    audit(sys.argv[1])
