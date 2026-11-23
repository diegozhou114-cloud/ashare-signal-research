"""Seal additive v128/v129 results while retaining an existing old-link anomaly."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PARENT = 'data_research/asr_v64/continuation_v127_record_dates_20261119.json'
OUTPUT = 'data_research/asr_v64/continuation_v129_complete_rights_20261119.json'
BASE = '15c7f831a'


def read(path): return json.loads((ROOT/path).read_text())
def sha(path): return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def write(path,value):
    with (ROOT/path).open('x') as stream:
        json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')


def run():
    parent=read(PARENT); chain, inherited, anomalies, unsigned_links = [],{},[],[]
    cursor=PARENT
    while cursor:
        assert cursor not in chain;chain.append(cursor);node=read(cursor)
        for k in ('artifact_sha256','source_binding_input_sha256','protected_code_sha256','frozen_sha256'):
            for path,digest in node.get(k,{}).items():
                assert path not in inherited or inherited[path]==digest, path
                inherited[path]=digest
        previous=node.get('previous')
        if previous and 'previous_sha256' not in node:
            unsigned_links.append(dict(parent=cursor,previous=previous,previous_sha256_supplied=False))
        elif previous and sha(previous)!=node['previous_sha256']:
            anomalies.append(dict(parent=cursor,previous=previous,stored=node['previous_sha256'],actual=sha(previous)))
        cursor=previous
    expected=read('reports_v3/asr_v127/inherited_hash_verification_20261119.json')['ancestry_link_anomalies']
    assert anomalies==expected and len(anomalies)==1
    for path,digest in inherited.items(): assert sha(path)==digest,path
    write('reports_v3/asr_v129/inherited_hash_verification_20261119.json',dict(
        status='PASS_FROZEN_BYTES_WITH_ONE_PREEXISTING_PARENT_LINK_ANOMALY',
        verified_at=datetime.now(timezone.utc).isoformat(),recursive_continuation_count=len(chain),
        inherited_unique_files_checked=len(inherited),chain=chain,ancestry_link_anomalies=anomalies,
        old_links_without_explicit_parent_sha256=unsigned_links,
        new_direct_parent_sha256=sha(PARENT),new_direct_parent_link_verified=True,
        old_files_rewritten=False,ancestry_metadata_fully_certified=False))
    diff=subprocess.check_output(['git','diff','--name-status',BASE],cwd=ROOT,text=True).splitlines()
    assert diff and all(row.startswith('A\t') for row in diff)
    changed=[row.split('\t')[1] for row in diff]
    check=subprocess.run(['git','diff','--check',BASE],cwd=ROOT,capture_output=True,text=True)
    assert check.returncode==2 and check.stdout.strip()=='deferred_sleeve_v129.py:97: new blank line at EOF.' and not check.stderr
    swift=sha('research/macos_sim_probe.swift')
    assert swift=='e8e18b8080fee29c765e746fed4707d086ecb5498e781940ee12025e1ebcba6b'
    write('reports_v3/asr_v129/validation_notes_20261119.json',dict(
        strict_whitespace_passed=False,known_inherited_execution_copy_finding=check.stdout.strip(),
        other_whitespace_passed=True,source_failure_retained='reports_v3/asr_v128/recorder_failure_20261119.json',
        all_tracked_changes_additions=True,unrelated_swift_sha256=swift,unrelated_swift_unchanged=True))
    source=read('reports_v3/asr_v128/complete_rights_sources_20261119/source_verification.json')
    audit=read('reports_v3/asr_v129/complete_rights_audit_20261119/verification.json')
    replay=read('reports_v3/asr_v129/complete_rights_replay_20261119/summary.json')
    assert source['status']=='PASS_V128_ALL44_TWO_COMPLETE_ISSUER_EVENTS'
    assert audit['status']=='PASS_V129_COMPLETE_RIGHTS_FEES_CASH_SHARES_TAX_6030_MERGE'
    assert audit['prior_resolved_preserved']==parent['actual_results']['resolved']
    assert audit['totals']==dict(resolved=4374,unresolved_mature=1647,immature=9)
    input_files=dict(parent['source_binding_input_sha256'])
    for protocol in ('research/asr_v128_complete_rights_review.json','research/asr_v128_complete_rights_audit.json',
                     'research/asr_v129_complete_rights_replay.json','research/asr_v129_complete_replay_audit.json'):
        for path,digest in read(protocol)['frozen_sha256'].items():
            assert sha(path)==digest,path
            assert path not in input_files or input_files[path]==digest,path
            input_files[path]=digest
    artifacts={p:sha(p) for p in changed}
    for folder in ('reports_v3/asr_v128','reports_v3/asr_v129','data_research/asr_v129'):
        artifacts.update({str(p.relative_to(ROOT)):sha(p) for p in (ROOT/folder).rglob('*') if p.is_file()})
    source_paths={r['kind']:r['path'] for r in parent['current_economic_sources']}
    source_paths['v129']='data_research/asr_v129/complete_rights_replay_20261119/cases.jsonl.gz'
    counts=audit['economic_source_case_counts']
    actual=dict(parent['actual_results'],resolved=4374,unresolved_mature=1647,
        primary_known_record_unknown_terms_unique_items=42,primary_source_unique_date_symbol_reason=3263)
    checkpoint=dict(saved_at=datetime.now(timezone.utc).isoformat(),phase='v128-v129-two-complete-rights-events-18-replays',
        previous=PARENT,previous_sha256=sha(PARENT),goal_status='active',model_goal_completed=False,
        this_goal_turn_classification='PROGRESS_TWO_COMPLETE_RIGHTS_THREE_NEWLY_SETTLED_COST_SCENARIOS_NO_NEW_UNSEEN_SAMPLES',
        constraints=parent['constraints'],active_capture=None,active_tool_sessions=[],
        latest_document='docs/asr-complete-rights-and-source-routing-2026-11-19.md',
        latest_source_audit='reports_v3/asr_v128/complete_rights_sources_20261119/source_verification.json',
        latest_source_protocol='research/asr_v128_complete_rights_audit.json',
        latest_economic_audit='reports_v3/asr_v129/complete_rights_audit_20261119/verification.json',
        latest_classifications='data_research/asr_v129/complete_rights_audit_20261119/classifications.jsonl.gz',
        current_catalog=parent['current_catalog'],
        current_economic_sources=[dict(kind=k,cases=counts[k],path=source_paths[k]) for k in source_paths],
        actual_results=actual,
        iteration=dict(source_review_targets=44,new_source_pdfs=27,new_source_pages=72,source_negative_controls_rejected=33,
            added_complete_events=2,ledger_tests_passed=4,account_replays=18,changed_traces=6,traces_unchanged=12,
            new_settled_cost_scenarios=3,new_settled_signal_days=1,newly_settled_model='ridge',
            independent_economic_negative_controls_rejected=11,simulated_fill_row_count_delta=51,
            new_model_fits=0,new_signals=0,new_unseen_return_samples=0,new_http_requests=0),
        multisource=parent['multisource'],preserved_failures=parent['preserved_failures']+['reports_v3/asr_v128/recorder_failure_20261119.json'],
        validation_limits=dict(inherited_parent_link_anomalies=anomalies,strict_whitespace_passed=False,
            known_execution_copy_EOF_finding=check.stdout.strip(),old_frozen_file_bytes_verified=True),
        next_actions=[
            'Use latest v129 queues and all six economic source kinds. Preserve the three new Ridge cost scenarios and all4371 earlier settlements.',
            'Prioritize actual source evidence for sz002665 2015-04-24/27/28/29/30 and 2015-05-04 previous-session input. Reuse existing negative coverage receipts; do not repeat already failed providers without a new reason. No synthetic bars or absence-as-suspension.',
            'Continue326 primary record-date ambiguities and42 complete-term gaps. If adopting explicit post-distribution unchanged-capital text as zero evidence, preregister a separate proof domain/negative controls before adoption or returns.',
            'AKShare raw routing EM to Sina already qualified; keep exact unrounded Sina factors distinct from raw-price redundancy. Independent exact factor backup still unqualified.',
            'For current-day forward capture use sealed v125 adapter only after15:10 and fresh complete directories/dated status evidence. sz000635 current suspension evidence remains open; no current close signal registered here.',
            'No model training, tuning or promotion until source coverage and honest temporal validation support it. Goal remains active.'],
        artifact_sha256=artifacts,source_binding_input_sha256=input_files,unrelated_swift_sha256=swift,
        qualified_win_rate=None,model_promoted=False,git_push_performed=False)
    write(OUTPUT,checkpoint)
    # Recheck the complete checkpoint references, including the new direct link.
    assert sha(checkpoint['previous'])==checkpoint['previous_sha256']
    for path,digest in {**input_files,**artifacts}.items(): assert sha(path)==digest,path
    write('reports_v3/asr_v129/closure.json',dict(status='SEALED_V128_V129_WITH_EXPLICIT_OLD_LINK_AND_COPY_FORMAT_LIMITS',
        verified_at=datetime.now(timezone.utc).isoformat(),scope_base=BASE,
        scope_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        all_changes_additions=True,current_state_hash_checks=len(set(input_files)|set(artifacts)),
        inherited_unique_files_checked=len(inherited),inherited_continuations_checked=len(chain),
        old_parent_link_anomalies=len(anomalies),new_parent_link_verified=True,strict_whitespace_passed=False,
        known_whitespace_findings=1,other_whitespace_passed=True,unrelated_swift_unchanged=True,
        continuation=OUTPUT,continuation_sha256=sha(OUTPUT),synchronized_replays=18,new_complete_cost_scenarios=3,
        new_complete_signal_days=1,new_model_fits=0,new_unseen_return_samples=0,model_goal_completed=False,git_push_performed=False))
    print(dict(sealed=OUTPUT,inherited_files=len(inherited),recursive_continuations=len(chain),current_files=len(set(input_files)|set(artifacts))))


if __name__=='__main__': run()
