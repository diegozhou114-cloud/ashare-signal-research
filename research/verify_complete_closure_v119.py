"""Seal this rights tranche and inherited hashes without repeating old tasks."""
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def read(path): return json.loads((ROOT / path).read_text())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for path,digest in spec['input_sha256'].items(): assert sha(path) == digest,path
    previous = read(spec['previous_continuation']); inherited = {}
    for group in ('artifact_sha256','source_binding_input_sha256','protected_code_sha256'):
        for path,digest in previous[group].items(): assert sha(path) == digest,path
        inherited[group] = len(previous[group])
    assert sha('research/macos_sim_probe.swift') == previous['unrelated_swift_sha256']
    statuses = subprocess.check_output(['git','diff','--name-status',spec['all_additions_base'],'HEAD'],cwd=ROOT,text=True).splitlines()
    assert all(line.startswith('A\t') for line in statuses)
    subprocess.run(['git','diff','--check',spec['previous_archive'],'HEAD','--',*spec['whitespace_paths']],cwd=ROOT,check=True,capture_output=True)
    source,account = read(spec['source_audit']),read(spec['account_audit'])
    assert source['status'] == 'PASS_V118A_ALL26_REVIEWED_TWO_COMPLETE_DERIVED_ZERO_EVENTS'
    assert source['source_documents'] == 27 and source['source_pages_reparsed'] == 85 and source['unknown_events_preserved'] == 24
    assert len(source['negative_controls_rejected']) == 26 and len(source['accepted_events']) == 2
    assert account['status'] == 'PASS_V119_18_REPLAYS_9_NEWLY_COMPLETE_CASH_SHARES_TAX_6030_MERGE'
    assert len(account['negative_controls_rejected']) == 9 and account['replayed_cases'] == 18
    assert account['totals'] == dict(resolved=4371,unresolved_mature=1650,immature=9)
    assert len(account['newly_resolved_cases']) == 9 and account['prior_resolved_preserved'] == 4362
    for path,digest in account['output_sha256'].items(): assert sha(path) == digest,path
    kinds,results = Counter(),[]
    with gzip.open(ROOT / spec['classifications'],'rt') as stream:
        for line in stream:
            row = json.loads(line); kinds[row['economic_source_kind']] += 1; results.append(row['result'])
    assert kinds == dict(v95a=5823,v113=18,v117=171,v119=18)
    assert results == read(spec['case_results']) and len(results) == 6030
    for path in spec['preserved_failures']: assert (ROOT / path).is_file()
    assert read(spec['ledger_contract'])['status'] == 'PASS_V119A_THREE_SEALED_LEDGER_TESTS_AND_EXACT_EXECUTION_CONTRACT'
    report = dict(status='PASS_V119_COMPLETE_RIGHTS_SOURCE_REPLAY_NEW_ONLY_CLOSURE',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),auditor_sha256=sha(__file__),
        inherited_groups_verified=inherited,new_artifact_hashes_verified=len(spec['input_sha256']),
        all_additions_since_base=True,tracked_added_files=len(statuses),unrelated_swift_unchanged=True,
        scoped_new_code_protocol_report_document_whitespace_passed=True,whole_history_whitespace_passed=None,
        source_negative_controls=26,economic_negative_controls=9,replayed_cases=18,newly_resolved_cases=9,
        totals=account['totals'],economic_source_case_counts=dict(kinds),preserved_failure_paths=spec['preserved_failures'],
        old_tasks_repeated=0,new_http_requests=0,new_model_fits=0,new_unseen_return_samples=0,
        qualified_win_rate=None,whole_history_net_metrics=None,model_promoted=False,goal_completed=False)
    with (ROOT / spec['output']).open('x') as stream:
        json.dump(report,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')
    print(report)


if __name__ == '__main__': run(sys.argv[1])
