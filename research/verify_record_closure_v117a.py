"""Seal new evidence without rerunning old collectors, replays or audits."""
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def sha(p): return hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
def read(p): return json.loads((ROOT / p).read_text())


def run(protocol):
    spec = read(protocol)
    assert subprocess.check_output(['git','show','HEAD:' + protocol],cwd=ROOT) == (ROOT / protocol).read_bytes()
    for p,h in spec['input_sha256'].items(): assert sha(p) == h,p
    previous = read(spec['previous_continuation']); inherited = {}
    for group in ('artifact_sha256','source_binding_input_sha256','protected_code_sha256'):
        for p,h in previous[group].items(): assert sha(p) == h,p
        inherited[group] = len(previous[group])
    assert sha('research/macos_sim_probe.swift') == previous['unrelated_swift_sha256']
    statuses = subprocess.check_output(['git','diff','--name-status',spec['all_additions_base'],'HEAD'],cwd=ROOT,text=True).splitlines()
    assert all(line.startswith('A\t') for line in statuses)
    subprocess.run(['git','diff','--check',spec['previous_archive'],'HEAD','--',*spec['whitespace_paths']],cwd=ROOT,check=True,capture_output=True)
    source = read(spec['source_audit']); account = read(spec['account_audit'])
    assert source['status'] == 'PASS_V116_ALL367_INVENTORY_21_PDFS_68_PAGES_20_PRIMARY_DATE_EVENTS'
    assert len(source['negative_controls_rejected']) == 17 and len(source['verified_date_events']) == 20
    assert account['status'] == 'PASS_V117A_189_REPLAYS_20_DATE_FLAGS_6030_RESULTS_CASH_SHARES_PREFIXES'
    assert len(account['negative_controls_rejected']) == 6 and account['replayed_cases'] == 189
    assert account['totals'] == dict(resolved=4362,unresolved_mature=1659,immature=9)
    assert account['newly_resolved_cases'] == 0 and account['prior_resolved_preserved'] == 4362
    for p,h in account['output_sha256'].items(): assert sha(p) == h,p
    kinds,results = Counter(),[]
    with gzip.open(ROOT / spec['classifications'],'rt') as f:
        for line in f:
            row = json.loads(line);kinds[row['economic_source_kind']] += 1;results.append(row['result'])
    assert kinds == dict(v95a=5823,v113=18,v117=189)
    assert results == read(spec['case_results']) and len(results) == 6030
    for path in spec['preserved_failures']: assert (ROOT / path).is_file()
    assert not (ROOT / 'reports_v3/asr_v117/record_date_replay_20261118/verification.json').exists()
    assert not (ROOT / 'data_research/asr_v117/record_date_replay_20261118/classifications.jsonl.gz').exists()
    report = dict(status='PASS_V117A_SOURCE_REPLAY_AND_NEW_ONLY_ARCHIVE_CLOSURE',
        verified_at=datetime.now(timezone.utc).isoformat(),protocol_sha256=sha(protocol),auditor_sha256=sha(__file__),
        inherited_groups_verified=inherited,new_artifact_hashes_verified=len(spec['input_sha256']),
        all_additions_since_base=True,tracked_added_files=len(statuses),unrelated_swift_unchanged=True,
        scoped_new_code_protocol_report_document_whitespace_passed=True,whole_history_whitespace_passed=None,
        source_negative_controls=17,economic_negative_controls=6,replayed_cases=189,
        totals=account['totals'],economic_source_case_counts=dict(kinds),
        preserved_failure_paths=spec['preserved_failures'],old_tasks_repeated=0,new_http_requests=0,
        new_model_fits=0,new_unseen_return_samples=0,qualified_win_rate=None,whole_history_net_metrics=None,
        model_promoted=False,goal_completed=False)
    with (ROOT / spec['output']).open('x') as f:
        json.dump(report,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    print(json.dumps(report,ensure_ascii=False))


if __name__ == '__main__': run(sys.argv[1])
