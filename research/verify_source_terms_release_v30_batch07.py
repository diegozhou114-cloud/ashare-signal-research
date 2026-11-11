"""Check batch07 publication, preserved history and independent counterexamples."""
from copy import deepcopy
import json
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import audit_source_terms_v30_batch07 as audit

PUB=ROOT/'reports_v3/asr_v30/batch07'
AUDIT_COMMIT='78b103d'


def run():
    target=PUB/'release_verification.json'
    if target.exists():raise ValueError('Do not overwrite publication evidence')
    receipt=audit.load('reports_v3/asr_v30/batch07/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch07.py')==receipt['audit_source_sha256']
    for p in ['audit_source_terms_v30_batch07.py','reports_v3/asr_v30/batch07/evidence_audit.json','reports_v3/asr_v30/batch07/required_checks.json']:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',AUDIT_COMMIT+':'+p],cwd=ROOT)
    repeated=audit.audit();assert all(repeated[k]==v for k,v in receipt.items() if k!='audited_at')
    base=receipt['previous_release_commit']
    prior=json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT));current=audit.load('reports_v3/validation.json')
    assert all(current[k]==v for k,v in prior.items() if k!='latest_research')
    assert current['prior_latest_research_before_v30_batch07']==prior['latest_research']
    assert current['latest_research']=='asr_v30_remaining_source_terms_batch07'
    section=current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run']==800
    assert (section['batch_documents'],section['batch_readable_pdfs'],section['batch_unreadable_documents'])==(20,20,0)
    assert section['all_associated_documents_reviewed'] is True
    assert (section['cumulative_reviewed_events'],section['cumulative_unreviewed_events'])==(178,38)
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',base+':'+p],cwd=ROOT).decode();heading,body=before.split('\n\n',1)
        after=(ROOT/p).read_text();assert after.startswith(heading+'\n\n') and after.endswith(body),p
    review=audit.load('reports_v3/asr_v30/batch07/source_review.json')
    events={e['index']:e for e in review['events']};originals={e['index']:e for e in audit.load('reports_v3/asr_v30/batch07/visual_pack.json')}
    controls=[]

    def challenge(name,i,mutate):
        changed=deepcopy(events[i]);mutate(changed)
        try:audit.verify_semantics(changed,originals[i])
        except (AssertionError,ValueError,KeyError,TypeError):controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected mutation: '+name)

    challenge('known_cash_omitted',158,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('per10_cash_claimed_per_share',156,lambda e:e['fields']['gross_cash_per_share'].update(value='3.60',unit_shares=1))
    challenge('final_cash_precision_rewritten',154,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='2'))
    challenge('final_transfer_precision_rewritten',157,lambda e:e['fields']['transfer_per_share'].update(literal_amount='7'))
    challenge('shared_cash_unit_confused_with_bonus',160,lambda e:e['fields']['gross_cash_per_share'].update(value='0.6',literal_amount='6.00'))
    challenge('known_zero_omitted',172,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('unknown_bonus_filled_zero',168,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('unchanged_capital_called_explicit_zero',169,lambda e:e['fields']['transfer_per_share'].update(value='0'))
    challenge('cross_page_zero_suffix_missing',166,lambda e:e['fields']['transfer_per_share']['evidence'].pop())
    challenge('calculated_initial_called_announced',154,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.2'))
    challenge('initial_precision_rewritten',170,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='0.4750'))
    challenge('qfii_called_personal_initial',161,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.09'))
    challenge('supplement_called_direct_rate',156,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))
    challenge('supplement_units_rewritten',172,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))
    challenge('supplement_precision_rewritten',164,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.2'))
    challenge('no_supplement_called_long_exemption',165,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))
    challenge('initial_five_percent_erased',170,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))
    challenge('unconfirmed_holder_deadline_called_custody_payment',155,lambda e:e['fields']['cash_pay_date_announced'].update(value='2026-09-18'))
    challenge('year_end_process_called_custody_payment',155,lambda e:e['fields']['cash_pay_date_announced'].update(value='2026-12-31'))
    challenge('alias_without_depository_definition',173,lambda e:e['fields']['cash_pay_date_announced']['evidence'].pop(0))
    challenge('cash_payment_called_share_credit',165,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))
    challenge('unsupported_action_listing_certified',165,lambda e:e['fields'].update(first_trading_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))
    challenge('reference_called_actual_cash',159,lambda e:e['fields']['gross_cash_per_share'].update(value='0.4971714'))
    challenge('reference_role_erased',154,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))
    challenge('employee_buyback_called_account_execution',155,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_EXECUTION'))
    challenge('printed_meeting_date_silently_corrected',165,lambda e:e['excluded_roles'][0].update(value='2013年5月18日'))
    challenge('reference_conflict_erased',166,lambda e:e.update(source_conflicts=[]))
    challenge('reference_conflict_resolved_by_guess',166,lambda e:e['source_conflicts'][0].update(resolved=True))
    challenge('positive_bonus_called_zero',160,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('mixed_bonus_cash_denominator_50_percent',160,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.5',over_one_month_through_one_year_inclusive='0.25',over_one_year='0')))
    challenge('mixed_bonus_initial_rate_assumed',160,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))
    challenge('bonus_face_value_assumed',160,lambda e:e['tax_terms'].update(bonus_tax_basis_per_share='0.6'))
    challenge('unproven_transfer_tax_exemption',163,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX'))
    challenge('unproven_mixed_transfer_rates',157,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))
    challenge('transfer_per10_called_per_share',168,lambda e:e['fields']['transfer_per_share'].update(value='4.00',unit_shares=1))
    challenge('known_credit_date_omitted',160,lambda e:e['fields']['share_credit_date_announced'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('fractional_rounding_rule_erased',163,lambda e:e.update(allocation_rounding_evidence=[]))
    challenge('issuer_terms_called_real_settlement',172,lambda e:e.update(actual_tax_payment_verified=True))
    challenge('known_transfer_omitted',168,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    spec=audit.load('research/asr_v30_remaining_source_terms.json')
    progress=audit.load('reports_v3/asr_v30/batch07/term_review_progress.json');summary=audit.load('reports_v3/asr_v30/batch07/summary.json')
    for name in ['missing_unreviewed_row','earlier_batch_settlement_promoted','unreviewed_ratio_invented','summary_reviewed_count_inflated']:
        changed=deepcopy(progress);s=deepcopy(summary)
        if name=='missing_unreviewed_row':changed.pop(next(i for i,r in enumerate(changed) if r['review_state']=='UNREVIEWED'))
        if name=='earlier_batch_settlement_promoted':changed[0]['settlement_pass']=True
        if name=='unreviewed_ratio_invented':next(r for r in changed if r['review_state']=='UNREVIEWED')['source_verified_ratios']['bonus_per_share']='0'
        if name=='summary_reviewed_count_inflated':s['cumulative_reviewed_events']+=1
        try:audit.verify_progress(spec,review,changed,s)
        except AssertionError:controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected progress mutation: '+name)
    required=audit.load('reports_v3/asr_v30/batch07/required_checks.json')
    assert required['status']=='PASS' and required['tests']==12 and required['included_in_regression_tests']==800
    assert [c['command'] for c in required['checks']]==['.venv/bin/python '+p for p in ['test_execution_v3.py','test_calendar_v3.py','test_safety.py']]
    for check,count in zip(required['checks'],[5,3,4]):
        assert check['exit_code']==0 and re.search(r'Ran '+str(count)+r' tests',check['output']) and '\nOK\n' in check['output']
    report=ROOT/'docs/asr-v30-source-terms-batch07-2026-11-11.md'
    links=[(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)',report.read_text())]
    assert len(controls)==43 and all(p.exists() or p==target for p in links)
    value=dict(status='PASS',source_registration_commit='0b6d8e7',source_result_freeze_commit=audit.FREEZE,independent_audit_commit=AUDIT_COMMIT,
        independent_audit_repeated=True,audit_source_matches_success_receipt=True,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118,previous_release_files_verified=141,frozen_new_files_verified=17,additional_tamper_controls=controls,
        regression_tests=800,direct_required_tests=12,direct_required_tests_included_in_800=True,
        associated_documents=20,readable_pdfs=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        cumulative_reviewed_events=178,remaining_unreviewed_events=38,issuer_complete_events=28,full_event_terms_remaining=188,full178_review_complete=False,
        new_settlement_passes=0,real_settlement_error_cny=None,qualified_win_rate=None,
        source_script_sha256=audit.sha(Path(__file__)),report_sha256=audit.sha(report),audit_receipt_sha256=audit.sha(PUB/'evidence_audit.json'),
        required_status_sha256={p:audit.sha(ROOT/p) for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md','reports_v3/validation.json']})
    with target.open('x') as f:json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
    assert all(p.exists() for p in links);print(value)


if __name__=='__main__':
    try:run()
    except Exception:
        with (PUB/('release_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(),source_script_sha256=audit.sha(Path(__file__))),f,ensure_ascii=False,indent=2);f.write('\n')
        raise
