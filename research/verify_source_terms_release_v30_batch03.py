"""Check publication history and challenge batch03's independent audit path."""
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import audit_source_terms_v30_batch03 as audit

PUB = ROOT/'reports_v3/asr_v30/batch03'
AUDIT_COMMIT = 'f218422'


def run():
    target = PUB/'release_verification.json'
    if target.exists(): raise ValueError('Do not overwrite publication evidence')
    receipt = audit.load('reports_v3/asr_v30/batch03/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch03.py') == receipt['audit_source_sha256']
    for p in ['audit_source_terms_v30_batch03.py','reports_v3/asr_v30/batch03/evidence_audit.json','reports_v3/asr_v30/batch03/required_checks.json']:
        assert (ROOT/p).read_bytes() == subprocess.check_output(['git','show',AUDIT_COMMIT+':'+p],cwd=ROOT)
    repeated = audit.audit()
    assert all(repeated[k] == v for k,v in receipt.items() if k != 'audited_at')
    contract = audit.load('research/asr_v30_batch03_result_contract.json');base = contract['previous_release_commit']
    prior = json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT));current = audit.load('reports_v3/validation.json')
    assert all(current[k] == v for k,v in prior.items() if k != 'latest_research')
    assert current['prior_latest_research_before_v30_batch03'] == prior['latest_research']
    assert current['latest_research'] == 'asr_v30_remaining_source_terms_batch03'
    section = current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run'] == 660
    assert section['batch_documents'] == 24 and section['batch_readable_pdfs'] == 23 and section['batch_unreadable_documents'] == 1
    assert section['all_associated_documents_reviewed'] is False
    assert section['cumulative_reviewed_events'] == 98 and section['cumulative_unreviewed_events'] == 118
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before = subprocess.check_output(['git','show',base+':'+p],cwd=ROOT).decode();heading,body = before.split('\n\n',1)
        after = (ROOT/p).read_text();assert after.startswith(heading+'\n\n') and after.endswith(body),p
    review = audit.load('reports_v3/asr_v30/batch03/source_review.json')
    events = {e['index']:e for e in review['events']};originals = {e['index']:e for e in audit.load('reports_v3/asr_v30/batch03/visual_pack.json')}
    controls = []

    def challenge(name,i,mutate):
        changed = deepcopy(events[i]);mutate(changed)
        try: audit.verify_semantics(changed,originals[i])
        except (AssertionError,ValueError,KeyError,TypeError): controls.append(dict(control=name,rejected=True))
        else: raise AssertionError('Undetected mutation: '+name)

    challenge('known_cash_omitted',65,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('per10_cash_claimed_per_share',74,lambda e:e['fields']['gross_cash_per_share'].update(value='4.30',unit_shares=1))
    challenge('literal_precision_rewritten',74,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='4.3'))
    challenge('unknown_bonus_filled_zero',65,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('zero_assertion_without_clause',74,lambda e:e['fields']['bonus_per_share']['evidence'].clear())
    challenge('hkd_cash_substituted_for_cny',68,lambda e:e['fields']['gross_cash_per_share'].update(value='2.49'))
    challenge('annual_dividend_substituted_for_final',68,lambda e:e['fields']['gross_cash_per_share'].update(value='5.09'))
    challenge('earlier_plan_replaces_final_cash',71,lambda e:e['fields']['gross_cash_per_share'].update(value='0.3587'))
    challenge('supplementary_replaces_implementation',71,lambda e:e.update(implementation_source_id='1221433508'))
    challenge('reference_replaces_actual_cash',83,lambda e:e['fields']['gross_cash_per_share'].update(value='0.1293'))
    challenge('equal_reference_role_erased',74,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))
    challenge('ex_date_replaces_payment',78,lambda e:e['fields']['cash_pay_date_announced'].update(value=e['ex_date']))
    challenge('rounded_initial_recomputed',66,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.266399'))
    challenge('initial_tax_added_twice',77,lambda e:e['tax_terms']['final_rates'].update(one_month_inclusive='0.25'))
    challenge('legacy_long_period_exempted',80,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))
    challenge('derived_rates_called_direct',85,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))
    challenge('institutional_amount_called_personal_literal',70,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.392'))
    challenge('qfii_amount_called_personal_initial',68,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='2.06244'))
    challenge('final_net_replaces_initial',82,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.368'))
    challenge('final_tax_bands_swapped',82,lambda e:e['tax_terms']['final_net_cash_per_share_announced'].update(one_month_inclusive='0.414'))
    challenge('unavailable_source_dropped',80,lambda e:e['documents'].pop())
    challenge('unavailable_source_marked_reviewed',80,lambda e:e.update(all_associated_documents_reviewed=True))
    challenge('unavailable_source_marked_complete',80,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))
    challenge('disclosure_anomaly_corrected',80,lambda e:e['source_conflicts'][0].update(announced_disclosure='2014-06-19'))
    challenge('source_review_certifies_strategy',74,lambda e:e.update(full_strategy_replay_qualified=True))
    spec = audit.load('research/asr_v30_remaining_source_terms.json')
    progress = audit.load('reports_v3/asr_v30/batch03/term_review_progress.json');summary = audit.load('reports_v3/asr_v30/batch03/summary.json')
    for name in ['missing_unreviewed_row','earlier_batch_settlement_promoted','unreviewed_ratio_invented','summary_reviewed_count_inflated']:
        changed = deepcopy(progress);changed_summary = deepcopy(summary)
        if name == 'missing_unreviewed_row':changed.pop(next(i for i,r in enumerate(changed) if r['review_state'] == 'UNREVIEWED'))
        if name == 'earlier_batch_settlement_promoted':changed[0]['settlement_pass'] = True
        if name == 'unreviewed_ratio_invented':next(r for r in changed if r['review_state'] == 'UNREVIEWED')['source_verified_ratios']['bonus_per_share'] = '0'
        if name == 'summary_reviewed_count_inflated':changed_summary['cumulative_reviewed_events'] += 1
        try:audit.verify_progress(spec,review,changed,changed_summary)
        except AssertionError:controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected progress mutation: '+name)
    required = audit.load('reports_v3/asr_v30/batch03/required_checks.json')
    assert required['status'] == 'PASS' and required['tests'] == 12 and required['included_in_regression_tests'] == 660
    assert [c['command'] for c in required['checks']] == ['.venv/bin/python '+p for p in ['test_execution_v3.py','test_calendar_v3.py','test_safety.py']]
    for check,count in zip(required['checks'],[5,3,4]):
        assert check['exit_code'] == 0 and re.search(r'Ran '+str(count)+r' tests',check['output']) and '\nOK\n' in check['output']
    report = ROOT/'docs/asr-v30-source-terms-batch03-2026-11-11.md'
    links = [(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)',report.read_text())]
    assert len(controls) == 29 and all(p.exists() or p == target for p in links)
    value = dict(status='PASS',source_registration_commit='0b6d8e7',format_handling_commit='3a01aa0',source_result_freeze_commit=audit.FREEZE,independent_audit_commit=AUDIT_COMMIT,
        independent_audit_repeated=True,audit_source_matches_success_receipt=True,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118,previous_release_files_verified=43,frozen_new_files_verified=18,additional_tamper_controls=controls,
        regression_tests=660,direct_required_tests=12,direct_required_tests_included_in_660=True,
        associated_documents=24,readable_pdfs=23,unreadable_documents=1,all_associated_documents_reviewed=False,
        cumulative_reviewed_events=98,remaining_unreviewed_events=118,issuer_complete_events=8,full_event_terms_remaining=208,full178_review_complete=False,
        new_settlement_passes=0,real_settlement_error_cny=None,qualified_win_rate=None,
        source_script_sha256=audit.sha(Path(__file__)),report_sha256=audit.sha(report),audit_receipt_sha256=audit.sha(PUB/'evidence_audit.json'),
        required_status_sha256={p:audit.sha(ROOT/p) for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md','reports_v3/validation.json']})
    with target.open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
    assert all(p.exists() for p in links);print(value)


if __name__ == '__main__':
    try:run()
    except Exception:
        with (PUB/('release_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(),source_script_sha256=audit.sha(Path(__file__))),f,ensure_ascii=False,indent=2);f.write('\n')
        raise
