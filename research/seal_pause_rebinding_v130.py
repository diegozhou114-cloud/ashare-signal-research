"""Freeze v130 source-only classification and recursively verify inherited bytes."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
PARENT='data_research/asr_v64/continuation_v129_complete_rights_20261119.json'
OUTPUT='data_research/asr_v64/continuation_v130_pause_rebinding_20261119.json'
BASE='979ab647b'


def read(path):return json.loads((ROOT/path).read_text())
def sha(path):return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def write(path,value):
    with (ROOT/path).open('x') as stream:
        json.dump(value,stream,ensure_ascii=False,indent=2,allow_nan=False);stream.write('\n')


def run():
    parent=read(PARENT);chain=[];inherited={};anomalies=[];unsigned=[];cursor=PARENT
    while cursor:
        assert cursor not in chain;chain.append(cursor);node=read(cursor)
        for name in ('artifact_sha256','source_binding_input_sha256','protected_code_sha256','frozen_sha256'):
            for p,h in node.get(name,{}).items():
                assert p not in inherited or inherited[p]==h,p
                inherited[p]=h
        previous=node.get('previous')
        if previous and 'previous_sha256' not in node:unsigned.append(dict(parent=cursor,previous=previous))
        elif previous and sha(previous)!=node['previous_sha256']:
            anomalies.append(dict(parent=cursor,previous=previous,stored=node['previous_sha256'],actual=sha(previous)))
        cursor=previous
    for p,h in inherited.items():assert sha(p)==h,p
    assert anomalies==read('reports_v3/asr_v129/inherited_hash_verification_20261119.json')['ancestry_link_anomalies']
    assert len(anomalies)==1 and len(unsigned)==20
    diff=subprocess.check_output(['git','diff','--name-status',BASE],cwd=ROOT,text=True).splitlines()
    assert diff and all(r.startswith('A\t') for r in diff)
    changes=[r.split('\t')[1] for r in diff]
    subprocess.run(['git','diff','--check',BASE],cwd=ROOT,check=True)
    swift=sha('research/macos_sim_probe.swift');assert swift==parent['unrelated_swift_sha256']
    audit=read('reports_v3/asr_v130/no_sale_rebinding_audit_20261119/verification.json')
    summary=read('reports_v3/asr_v130/no_sale_rebinding_20261119/summary.json')
    assert audit['status']=='PASS_V130_REBOUND_SOURCES_UNCHANGED_ECONOMICS_ALL6030'
    assert audit['prior_resolved_preserved']==parent['actual_results']['resolved']==4374
    assert audit['totals']==dict(resolved=4377,unresolved_mature=1644,immature=9)
    assert len(audit['negative_controls_rejected'])==13 and audit['explained_unknown_inputs']==18
    for field in ('account_replays','new_fills','new_quotes','new_model_fits','new_http_requests','new_unseen_return_samples'):assert audit[field]==0
    inputs=dict(parent['source_binding_input_sha256'])
    for protocol in ('research/asr_v130_no_sale_rebinding.json','research/asr_v130_no_sale_rebinding_audit.json'):
        for p,h in read(protocol)['frozen_sha256'].items():
            assert sha(p)==h,p
            assert p not in inputs or inputs[p]==h,p
            inputs[p]=h
    for source in (audit,summary):
        for p,h in source['output_sha256'].items():assert sha(p)==h,p
    hash_report='reports_v3/asr_v130/inherited_hash_verification_20261119.json'
    write(hash_report,dict(status='PASS_ALL_FROZEN_FILE_BYTES_WITH_RETAINED_OLD_METADATA_LIMITS',
        verified_at=datetime.now(timezone.utc).isoformat(),recursive_continuation_count=len(chain),
        inherited_unique_files_checked=len(inherited),chain=chain,ancestry_link_anomalies=anomalies,
        old_links_without_explicit_parent_sha256=unsigned,new_direct_parent_sha256=sha(PARENT),
        new_direct_parent_link_verified=True,old_files_rewritten=False,ancestry_metadata_fully_certified=False))
    artifacts={p:sha(p) for p in changes}
    for directory in ('reports_v3/asr_v130','data_research/asr_v130'):
        artifacts.update({str(p.relative_to(ROOT)):sha(p) for p in (ROOT/directory).rglob('*') if p.is_file()})
    actual=dict(parent['actual_results'],resolved=4377,unresolved_mature=1644,primary_source_unique_date_symbol_reason=3257)
    checkpoint=dict(saved_at=datetime.now(timezone.utc).isoformat(),phase='v130-rebound-9audited-pause-intervals-latest6030',
        previous=PARENT,previous_sha256=sha(PARENT),goal_status='active',model_goal_completed=False,
        this_goal_turn_classification='PROGRESS_18_REBOUND_INPUTS_THREE_NEWLY_SETTLED_ASR_COST_SCENARIOS_NO_NEW_ECONOMICS',
        constraints=parent['constraints'],active_capture=None,active_tool_sessions=[],
        latest_document='docs/asr-inherited-pauses-rebound-2026-11-19.md',
        latest_source_audit=parent['latest_source_audit'],latest_source_protocol=parent['latest_source_protocol'],
        latest_economic_audit='reports_v3/asr_v130/no_sale_rebinding_audit_20261119/verification.json',
        latest_classifications='data_research/asr_v130/no_sale_rebinding_20261119/classifications.jsonl.gz',
        current_catalog=parent['current_catalog'],current_economic_sources=parent['current_economic_sources'],
        actual_results=actual,
        iteration=dict(source_intervals_rebound=9,source_pdfs=18,source_pages=19,quote_spans=20,
            explained_unknown_inputs=18,changed_classifications=3,prior_resolved_preserved=4374,
            new_complete_cost_scenarios=3,new_complete_signal_days=1,newly_settled_model='asr',
            independent_negative_controls_rejected=13,account_replays=0,new_fills=0,new_quotes=0,
            new_model_fits=0,new_signals=0,new_unseen_return_samples=0,new_http_requests=0),
        multisource=parent['multisource'],preserved_failures=parent['preserved_failures'],
        validation_limits=dict(ancestry_link_anomalies=anomalies,old_links_without_explicit_parent_sha256=len(unsigned),
            this_scope_whitespace_passed=True,old_frozen_file_bytes_verified=True,
            historical_format_and_parent_metadata_limits_retained=True),
        next_actions=[
            'Start from v130 classifications and the same6 economic source kinds. All4377settlements preserved; do not revert to v129 classifications.',
            'Before any future economic replay, apply every adopted no-sale source fact to each changed trace again and independently validate. A parent proof is not transferable without a new order/source predicate check; do not silently lose v130 inherited pause explanations.',
            'Current next gaps:326record ambiguities,42known-record incomplete rights,1fractional allocation,3257unique execution input issues. Scan existing primary metadata for unrepaired dates in chronological source-defined batches, not returns-based common-sample targeting.',
            'The2015-04-16 ranker still stops on sh6006662015-04-21record ambiguity; asr clearing the same signal does not expand the346common complete dates. Avoid claiming win-rate improvement.',
            'AKShare raw EM-to-Sina routing is implemented. Exact unrounded factor backup remains unqualified; absence of quotes never proves suspension.',
            'Use v125 current-day forward adapter only after15:10 with fresh complete directories and dated suspension evidence. No current-day signal registered this turn.',
            'Continue broad objective: source coverage, honest temporal tests, comparable frozen baselines, then evidence-driven algorithm/factor iteration. Model optimization goal remains active.'],
        artifact_sha256=artifacts,source_binding_input_sha256=inputs,unrelated_swift_sha256=swift,
        qualified_win_rate=None,model_promoted=False,git_push_performed=False)
    write(OUTPUT,checkpoint)
    for p,h in {**inputs,**artifacts}.items():assert sha(p)==h,p
    assert sha(checkpoint['previous'])==checkpoint['previous_sha256']
    write('reports_v3/asr_v130/closure.json',dict(status='SEALED_V130_ALL6030_SOURCE_ONLY_REBINDING',
        verified_at=datetime.now(timezone.utc).isoformat(),scope_base=BASE,
        scope_head=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),all_changes_additions=True,
        inherited_unique_files_checked=len(inherited),inherited_continuations_checked=len(chain),
        inherited_link_anomalies=1,old_links_without_explicit_parent_sha256=len(unsigned),new_parent_link_verified=True,
        current_hash_checks=len(set(inputs)|set(artifacts)),current_whitespace_passed=True,unrelated_swift_unchanged=True,
        continuation=OUTPUT,continuation_sha256=sha(OUTPUT),new_complete_cost_scenarios=3,new_complete_signal_days=1,
        new_model_fits=0,new_unseen_return_samples=0,model_goal_completed=False,git_push_performed=False))
    print(dict(sealed=OUTPUT,inherited_files=len(inherited),recursive_continuations=len(chain),current_files=len(set(inputs)|set(artifacts))))


if __name__=='__main__':run()
