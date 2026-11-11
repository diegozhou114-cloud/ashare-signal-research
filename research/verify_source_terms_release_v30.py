"""Verify publication preservation and independently challenge the frozen review."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import audit_source_terms_v30_batch01 as audit

PUB = ROOT/'reports_v3/asr_v30/batch01'


def run():
    target = PUB/'release_verification.json'
    if target.exists():
        raise ValueError('Do not overwrite release verification evidence')
    receipt = audit.load('reports_v3/asr_v30/batch01/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch01.py') == receipt['audit_source_sha256']
    assert (ROOT/'audit_source_terms_v30_batch01.py').read_bytes() == subprocess.check_output(['git', 'show', 'f909a7e:audit_source_terms_v30_batch01.py'], cwd=ROOT)
    repeated = audit.audit()
    assert all(repeated[k] == v for k, v in receipt.items() if k != 'audited_at')
    spec = audit.load('research/asr_v30_remaining_source_terms.json')
    previous = json.loads(subprocess.check_output(['git', 'show', spec['base_commit']+':reports_v3/validation.json'], cwd=ROOT))
    current = audit.load('reports_v3/validation.json')
    assert all(current[k] == v for k, v in previous.items() if k != 'latest_research')
    assert current['prior_latest_research_before_v30_remaining_source_terms'] == previous['latest_research']
    assert current['latest_research'] == 'asr_v30_remaining_source_terms_batch01'
    section = current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run'] == 600
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for file in ['MODEL_STATUS.md', 'CHANGELOG.md', 'reports_v3/fix_log.md']:
        before = subprocess.check_output(['git', 'show', spec['base_commit']+':'+file], cwd=ROOT).decode()
        heading, body = before.split('\n\n', 1); after = (ROOT/file).read_text()
        assert after.startswith(heading+'\n\n') and after.endswith(body), file
    events = {e['index']: e for e in audit.load('reports_v3/asr_v30/batch01/source_review.json')['events']}
    originals = {e['index']: e for e in audit.load('reports_v3/asr_v30/batch01/visual_pack.json')}
    controls = []

    def challenge(name, i, mutate):
        event = deepcopy(events[i]); mutate(event)
        try:
            audit.verify_semantics(event, originals[i])
        except (AssertionError, ValueError, KeyError, TypeError):
            controls.append(dict(control=name, rejected=True))
        else:
            raise AssertionError('Undetected financial mutation: '+name)

    challenge('unknown_bonus_filled_zero', 20, lambda e: e['fields']['bonus_per_share'].update(value='0'))
    challenge('known_cash_omitted', 20, lambda e: e['fields']['gross_cash_per_share'].update(value=None, status='UNKNOWN', evidence=[]))
    challenge('known_bonus_omitted', 22, lambda e: e['fields']['bonus_per_share'].update(value=None, status='UNKNOWN', evidence=[]))
    challenge('per10_unit_changed', 24, lambda e: e['fields']['gross_cash_per_share'].update(unit_shares=1))
    challenge('virtual_cash_substituted', 24, lambda e: e['fields']['gross_cash_per_share'].update(value='0.7682'))
    challenge('legacy_long_tax_exempted', 28, lambda e: e['tax_terms']['final_rates'].update(over_one_year='0'))
    challenge('mixed_bonus_cash_times_95_percent', 22, lambda e: e['tax_terms'].update(initial_net_cash_per_share_announced='0.1425'))
    challenge('final_net_substituted_for_initial', 33, lambda e: e['tax_terms'].update(initial_net_cash_per_share_announced='0.0776'))
    challenge('derived_tax_relabelled_direct', 42, lambda e: e['tax_terms'].update(initial_withholding_basis='EXPLICIT_ANNOUNCED_RATE_OR_TEMPORARY_NO_WITHHOLDING'))
    challenge('ex_date_substituted_for_payment', 26, lambda e: e['fields']['cash_pay_date_announced'].update(value=e['ex_date']))
    challenge('listing_substituted_for_credit', 38, lambda e: e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['first_trading_date_announced'])))
    challenge('source_anomaly_removed', 32, lambda e: e.update(source_conflicts=[]))
    challenge('financing_exclusion_removed', 35, lambda e: e.update(excluded_roles=[]))
    challenge('capital_tax_exemption_invented', 38, lambda e: e['tax_terms'].update(capital_transfer_tax_status='NO_TAX_EXPLICIT_ISSUER_STATEMENT'))
    challenge('source_review_qualifies_strategy', 24, lambda e: e.update(full_strategy_replay_qualified=True))
    challenge('supplement_replaces_implementation', 41, lambda e: e.update(implementation_source_id='1202562273'))
    review = audit.load('reports_v3/asr_v30/batch01/source_review.json')
    progress = audit.load('reports_v3/asr_v30/batch01/term_review_progress.json')
    summary = audit.load('reports_v3/asr_v30/batch01/summary.json')
    for kind in ['missing_unreviewed_row', 'old_row_settlement_promoted', 'unreviewed_ratio_invented', 'summary_progress_inflated']:
        changed_rows = deepcopy(progress); changed_summary = deepcopy(summary)
        if kind == 'missing_unreviewed_row':
            changed_rows.pop(next(i for i, r in enumerate(changed_rows) if r['review_state'] == 'UNREVIEWED'))
        if kind == 'old_row_settlement_promoted':
            changed_rows[0]['settlement_pass'] = True
        if kind == 'unreviewed_ratio_invented':
            next(r for r in changed_rows if r['review_state'] == 'UNREVIEWED')['source_verified_ratios']['bonus_per_share'] = '0'
        if kind == 'summary_progress_inflated':
            changed_summary['cumulative_reviewed_events'] += 1
        try:
            audit.verify_progress(spec, review, changed_rows, changed_summary)
        except AssertionError:
            controls.append(dict(control=kind, rejected=True))
        else:
            raise AssertionError('Undetected cumulative progress mutation: '+kind)
    required = audit.load('reports_v3/asr_v30/batch01/required_checks.json')
    assert required['status'] == 'PASS' and required['tests'] == 12 and required['included_in_regression_tests'] == 600
    assert [c['command'] for c in required['checks']] == ['.venv/bin/python '+f for f in ['test_execution_v3.py', 'test_calendar_v3.py', 'test_safety.py']]
    for check, count in zip(required['checks'], [5, 3, 4]):
        assert check['exit_code'] == 0 and re.search(r'Ran '+str(count)+r' tests', check['output']) and '\nOK\n' in check['output']
    report = ROOT/'docs/asr-v30-source-terms-batch01-2026-11-11.md'
    linked = [(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)', report.read_text())]
    assert all(p.exists() or p == target for p in linked)
    assert len(controls) == 20
    value = dict(status='PASS', source_registration_commit='0b6d8e7', source_result_freeze_commit='0dfbefa',
        complete_log_freeze_commit='220821c', independent_audit_commit='f909a7e', independent_audit_repeated=True,
        audit_source_matches_success_receipt=True, prior_validation_sections_unchanged=True, prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118, frozen_new_files_verified=18, additional_tamper_controls=controls,
        regression_tests=600, direct_required_tests=12, direct_required_tests_included_in_600=True,
        full178_review_complete=False, remaining_unreviewed_events=158, full_event_terms_remaining=214,
        new_settlement_passes=0, real_settlement_error_cny=None, qualified_win_rate=None,
        source_script_sha256=audit.sha(Path(__file__)), report_sha256=audit.sha(report), audit_receipt_sha256=audit.sha(PUB/'evidence_audit.json'),
        required_status_sha256={p: audit.sha(ROOT/p) for p in ['MODEL_STATUS.md', 'CHANGELOG.md', 'reports_v3/fix_log.md', 'reports_v3/validation.json']})
    with target.open('x') as f:
        json.dump(value, f, ensure_ascii=False, indent=2); f.write('\n')
    assert all(p.exists() for p in linked)
    print(value)


if __name__ == '__main__':
    try:
        run()
    except Exception:
        with (PUB/('release_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(), source_script_sha256=audit.sha(Path(__file__))), f, ensure_ascii=False, indent=2); f.write('\n')
        raise
