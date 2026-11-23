"""Archive independently accepted modern-rights replay and exact continuation."""
from datetime import datetime, timezone
import ast
import hashlib
import json
from pathlib import Path
import subprocess

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASE = '9d8ee3188'
PARENT = 'data_research/asr_v64/continuation_v135_date_replay_20261119.json'


def read(path): return json.loads((ROOT / path).read_bytes())
def sha(path): return hashlib.sha256((ROOT / path).read_bytes()).hexdigest()


def write(path, value):
    with (ROOT / path).open('x') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def run():
    replay_protocol = 'research/asr_v137_modern_rights_replay.json'
    audit_protocol = 'research/asr_v137a_modern_replay_audit.json'
    spec, audit_spec, prior = map(read, (replay_protocol, audit_protocol, PARENT))
    source_path = spec['source_audit']
    economic_path = audit_spec['report_directory'] + '/verification.json'
    source, economic = read(source_path), read(economic_path)
    summary = read(spec['report_directory'] + '/summary.json')
    inherited = read('reports_v3/asr_v137/inherited_hash_verification_20261119.json')
    assert source['status'] == 'PASS_V136_ALL82_CENSUS_TWO_MODERN_ISSUER_EVENTS'
    assert source['protocol_sha256'] == sha('research/asr_v136a_complete_rights_audit.json')
    assert economic['status'] == 'PASS_V137_TWO_MODERN_RIGHTS_ALL9PAUSES_FEES_CASH_SHARES_6030_MERGE'
    assert economic['protocol_sha256'] == sha(audit_protocol)
    assert economic['auditor_sha256'] == sha('research/verify_modern_replay_v137a.py')
    assert economic['totals'] == dict(resolved=4380, unresolved_mature=1641, immature=9)
    protected = {**spec['frozen_sha256'], **audit_spec['frozen_sha256']}
    for p, h in {**protected, **economic['output_sha256'], **summary['output_sha256']}.items(): assert sha(p) == h, p
    for p in ('research/asr_v136a_complete_rights_review.json', 'research/asr_v136a_complete_rights_audit.json'):
        for file, h in read(p)['frozen_sha256'].items(): assert sha(file) == h, file
    assert sha('research/macos_sim_probe.swift') == prior['unrelated_swift_sha256']
    changed = subprocess.check_output(['git', 'diff', '--name-status', BASE, '--'], cwd=ROOT, text=True).splitlines()
    assert all(row.startswith('A\t') for row in changed), changed
    whitespace = subprocess.run(['git', 'diff', '--check', BASE, '--'], cwd=ROOT, text=True, capture_output=True)
    assert whitespace.returncode == 2 and whitespace.stdout.strip() == 'deferred_sleeve_v137.py:97: new blank line at EOF.'
    paths = {row.split('\t', 1)[1] for row in changed}
    paths.update(('docs/asr-modern-rights-replay-2026-11-19.md', 'research/seal_modern_rights_v137.py'))
    for directory in ('reports_v3/asr_v136', 'reports_v3/asr_v136a', 'reports_v3/asr_v137',
            'reports_v3/asr_v137a', 'data_research/asr_v137', 'data_research/asr_v137a'):
        paths.update(str(p.relative_to(ROOT)) for p in (ROOT / directory).rglob('*') if p.is_file())
    for p in paths:
        if p.endswith('.py'): ast.parse((ROOT / p).read_bytes())
    artifact = {p:sha(p) for p in sorted(paths)}
    q = pd.read_csv(ROOT / (audit_spec['report_directory'] + '/interruption_queue.csv'))
    counts = q.reason.value_counts().to_dict()
    assert counts == dict(RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT=288,
        UNKNOWN_TERMS_FOR_PRIMARY_RECORD_DATE=80, MIXED_FRACTIONAL_ALLOCATION_UNKNOWN=1)
    compare = next(c for c in summary['comparisons'] if c['slippage_bps'] == 10)
    assert compare == prior['conditional_primary_comparison']
    sources = [dict(item, cases=economic['economic_source_case_counts'][item['kind']]) for item in spec['economic_sources']]
    sources.append(dict(kind='v137', cases=27, path=spec['data_directory'] + '/cases.jsonl.gz'))
    results = dict(cases=6030, mature=6021, resolved=4380, unresolved_mature=1641, immature=9,
        primary_common_resolved=346, primary_mature_cohorts=669,
        primary_record_ambiguous_unique_items=288, primary_known_record_unknown_terms_unique_items=80,
        primary_fractional_allocation_unknown_unique_items=1, primary_source_unique_date_symbol_reason=3257)
    continuation = 'data_research/asr_v64/continuation_v137_modern_rights_20261119.json'
    stamp = datetime.now(timezone.utc).isoformat()
    state = dict(saved_at=stamp, phase='v137-two-modern-issuer-events27replays6030merge-three-new-settlements',
        previous=PARENT, previous_sha256=sha(PARENT), goal_status='active', model_goal_completed=False,
        constraints=prior['constraints'], active_capture=None, active_tool_sessions=0,
        latest_document='docs/asr-modern-rights-replay-2026-11-19.md', latest_source_audit=source_path,
        latest_source_protocol='research/asr_v136a_complete_rights_audit.json', latest_economic_audit=economic_path,
        latest_classifications=audit_spec['data_directory'] + '/classifications.jsonl.gz',
        current_catalog=spec['catalog'], current_rights_ledger='derived_rights_settlement_v137.py',
        current_economic_sources=sources, actual_results=results,
        iteration=dict(source_census=82, inherited_unknown_reviews=42, new_date_event_screen=40,
            financial_source_documents=2, financial_source_pages=6, source_negative_controls=74,
            ledger_tests=9, account_replays=27, changed_traces=6, unchanged_traces=21,
            new_settlements=3, changed_fill_rows=57, economic_negative_controls=66),
        newly_resolved_loss=dict(signal_date='2018-05-28', model='asr_ranker_v58', slippage_bps=10,
            net_pnl_cny='-1762.45', is_new_unseen_return=False),
        new_interruption=dict(signal_date='2018-06-04', model='asr_ranker_v58', symbol='sz002696',
            date='2018-06-12', reason='RECORD_DATE_AMBIGUOUS_POSSIBLE_ENTITLEMENT'),
        multisource=prior['multisource'], latest_market_source_audit=prior['latest_market_source_audit'],
        conditional_primary_comparison=compare,
        preserved_failures=['reports_v3/asr_v136/source_record_attempt1_failure_20261119.json',
            'reports_v3/asr_v136a/source_audit_attempt1_failure_20261119.json',
            'reports_v3/asr_v137/ledger_unit_attempt1_failure_20261119.json',
            'reports_v3/asr_v137/replay_audit_attempt1_failure_20261119.json'],
        validation_limits=dict(prior['validation_limits'],
            inherited_unique_file_bytes_verified=5700, inherited_continuations=36,
            full_turn_whitespace_passed=False,
            frozen_new_format_issue='deferred_sleeve_v137.py:97 extra EOF newline inherited byte-for-byte from frozen extractor; preserved. Older v134 EOF issue also preserved.',
            other38_complete_financial_review_claimed=False, source_terms_do_not_certify_broker_receipts=True),
        next_actions=[
            'Read current80 known-record unknown-terms and288 record-ambiguity queues; prioritize by time/source completeness, never returns.',
            'Keep new sz002696/2018-06-12 ambiguity and the newly observed negative result.',
            'The existing42 unknown financial reviews remain inherited; remaining38 v134-date documents were only literal-zero screened, not all financially certified.',
            'Replays must use this latest classification, eight economic sources and v137 ledger; never regress to seven-source v135.',
            'For future rights or dates, preserve preregistration, all three models/costs, exact source ownership and fresh buy/sell/interval/all9pause checks.',
            'After comparable settlement, preregister literature-based candidates and leave a genuinely unseen chronological interval frozen. No optimization or model-strength claim yet.'],
        artifact_sha256=artifact, source_binding_input_sha256=protected,
        unrelated_swift_sha256=prior['unrelated_swift_sha256'], qualified_win_rate=None,
        model_promoted=False, git_push_performed=False)
    write(continuation, state)
    write('reports_v3/asr_v137/closure.json', dict(status='SEALED_V137_TWO_MODERN_SOURCES27REPLAYS6030MERGE_THREE_SETTLEMENTS',
        verified_at=stamp, scope_base=BASE, continuation=continuation, continuation_sha256=sha(continuation),
        new_direct_parent_link_verified=sha(PARENT) == state['previous_sha256'],
        inherited_unique_files_checked=inherited['inherited_unique_files_checked'],
        inherited_continuations_checked=inherited['recursive_continuation_count'],
        inherited_link_anomalies=len(inherited['ancestry_link_anomalies']), old_links_without_explicit_parent_sha256=20,
        new_artifacts_checked=len(artifact), unrelated_swift_unchanged=True, old_files_rewritten=False,
        actual_results=results, model_goal_completed=False, new_python_syntax_passed=True,
        full_turn_whitespace_passed=False, frozen_format_issue=state['validation_limits']['frozen_new_format_issue'],
        git_push_performed=False))
    print(dict(status='SEALED', artifacts=len(artifact), inherited_files=5700, resolved=4380,
        model_goal_completed=False, git_push_performed=False))


if __name__ == '__main__': run()
