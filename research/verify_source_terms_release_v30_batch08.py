"""Check batch08 publication, preserved history and independent counterexamples."""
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
import audit_source_terms_v30_batch08 as audit

PUB=ROOT/'reports_v3/asr_v30/batch08'
AUDIT_COMMIT='21b5fef'


def run():
    target=PUB/'release_verification.json'
    if target.exists():raise ValueError('Do not overwrite publication evidence')
    receipt=audit.load('reports_v3/asr_v30/batch08/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch08.py')==receipt['audit_source_sha256']
    for p in ['audit_source_terms_v30_batch08.py','reports_v3/asr_v30/batch08/evidence_audit.json','reports_v3/asr_v30/batch08/required_checks.json']:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',AUDIT_COMMIT+':'+p],cwd=ROOT)
    repeated=audit.audit();assert all(repeated[k]==v for k,v in receipt.items() if k!='audited_at')
    base=receipt['previous_release_commit']
    prior=json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT));current=audit.load('reports_v3/validation.json')
    assert all(current[k]==v for k,v in prior.items() if k!='latest_research')
    assert current['prior_latest_research_before_v30_batch08']==prior['latest_research']
    assert current['latest_research']=='asr_v30_remaining_source_terms_batch08'
    section=current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run']==840
    assert (section['batch_documents'],section['batch_readable_pdfs'],section['batch_unreadable_documents'])==(20,20,0)
    assert section['all_associated_documents_reviewed'] is True
    assert (section['cumulative_reviewed_events'],section['cumulative_unreviewed_events'])==(198,18)
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',base+':'+p],cwd=ROOT).decode();heading,body=before.split('\n\n',1)
        after=(ROOT/p).read_text();assert after.startswith(heading+'\n\n') and after.endswith(body),p
    review=audit.load('reports_v3/asr_v30/batch08/source_review.json')
    events={e['index']:e for e in review['events']};originals={e['index']:e for e in audit.load('reports_v3/asr_v30/batch08/visual_pack.json')}
    controls=[]

    def challenge(name,i,mutate):
        changed=deepcopy(events[i]);mutate(changed)
        try:audit.verify_semantics(changed,originals[i])
        except (AssertionError,ValueError,KeyError,TypeError):controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected mutation: '+name)

    challenge('known_cash_omitted',174,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('per10_cash_called_per_share',176,lambda e:e['fields']['gross_cash_per_share'].update(value='3.00',unit_shares=1))
    challenge('final_cash_precision_rewritten',175,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='2.70'))
    challenge('final_transfer_precision_rewritten',194,lambda e:e['fields']['transfer_per_share'].update(literal_amount='5'))
    for fragment in [0,1]:
        challenge('cross_page_cash_fragment_'+str(fragment)+'_missing',182,lambda e:e['fields']['gross_cash_per_share']['evidence'].pop(fragment))
    challenge('cross_page_method_erased',182,lambda e:e['fields']['gross_cash_per_share'].update(method='EXPLICIT_PER_UNIT'))
    challenge('explicit_zero_transfer_omitted',180,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('table_blank_called_bonus_zero',193,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('unchanged_capital_called_explicit_zero',186,lambda e:e['fields']['transfer_per_share'].update(value='0'))
    challenge('unannounced_personal_initial_synthesized',174,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.05'))
    challenge('initial_precision_rewritten',186,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='0.475'))
    challenge('qfii_net_called_personal_initial',192,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.27'))
    challenge('supplement_called_direct_final_rate',175,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))
    challenge('supplement_units_rewritten',184,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))
    challenge('supplement_precision_rewritten',180,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.012'))
    challenge('interrupted_medium_band_called_small_band',194,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(over_one_month_through_one_year_inclusive='0.160000'))
    challenge('interrupted_tax_second_page_erased',194,lambda e:e['tax_terms']['evidence'].pop(1))
    challenge('no_supplement_called_long_exemption',178,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))
    challenge('initial_five_percent_erased',183,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))
    challenge('printed_application_called_cash_date',190,lambda e:e['fields']['cash_pay_date_announced'].update(value='2018-03-29'))
    challenge('printed_signature_called_cash_date',181,lambda e:e['fields']['cash_pay_date_announced'].update(value='2021-06-06'))
    challenge('known_share_credit_omitted',191,lambda e:e['fields']['share_credit_date_announced'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('cash_date_called_unknown_share_credit',192,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))
    challenge('reference_called_actual_cash',182,lambda e:e['fields']['gross_cash_per_share'].update(value='0.1794179'))
    challenge('reference_role_erased',184,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))
    challenge('option_price_called_account_execution',176,lambda e:e['excluded_roles'][0].update(role='ACCOUNT_EXECUTION'))
    challenge('employee_collection_called_ordinary_account',178,lambda e:e['excluded_roles'][0].update(role='ORDINARY_ACCOUNT_DIVIDEND'))
    challenge('unremoved_template_called_connect_eligibility',181,lambda e:e['excluded_roles'][0].update(role='VERIFIED_STOCK_CONNECT_ELIGIBILITY'))
    challenge('restricted_self_payment_called_ordinary_account',187,lambda e:e['excluded_roles'][0].update(role='ORDINARY_ACCOUNT_DIVIDEND'))
    challenge('h_share_notice_called_a_share_payment',192,lambda e:e['excluded_roles'][0].update(role='A_SHARE_PAYMENT'))
    challenge('grant_price_called_account_execution',194,lambda e:e['excluded_roles'][0].update(role='ACCOUNT_EXECUTION'))
    challenge('eps_denominator_called_account_allocation',194,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_ALLOCATION'))
    challenge('signature_conflict_erased',181,lambda e:e.update(source_conflicts=[]))
    challenge('application_conflict_corrected_by_guess',190,lambda e:e['source_conflicts'][0].update(values=['2019年03月29日','2019年04月09日'],resolved=True))
    challenge('unproven_transfer_tax_exemption',183,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX'))
    challenge('unproven_mixed_transfer_rates',193,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))
    challenge('transfer_per10_called_per_share',190,lambda e:e['fields']['transfer_per_share'].update(value='7',unit_shares=1))
    challenge('fractional_rounding_rule_erased',191,lambda e:e.update(allocation_rounding_evidence=[]))
    for flag in ['actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified','actual_account_allocation_verified']:
        challenge('issuer_terms_promoted_'+flag,184,lambda e:e.update({flag:True}))
    challenge('known_transfer_omitted',194,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    spec=audit.load('research/asr_v30_remaining_source_terms.json')
    progress=audit.load('reports_v3/asr_v30/batch08/term_review_progress.json');summary=audit.load('reports_v3/asr_v30/batch08/summary.json')
    for name in ['missing_unreviewed_row','earlier_batch_settlement_promoted','unreviewed_ratio_invented','summary_reviewed_count_inflated']:
        changed=deepcopy(progress);s=deepcopy(summary)
        if name=='missing_unreviewed_row':changed.pop(next(i for i,r in enumerate(changed) if r['review_state']=='UNREVIEWED'))
        if name=='earlier_batch_settlement_promoted':changed[0]['settlement_pass']=True
        if name=='unreviewed_ratio_invented':next(r for r in changed if r['review_state']=='UNREVIEWED')['source_verified_ratios']['bonus_per_share']='0'
        if name=='summary_reviewed_count_inflated':s['cumulative_reviewed_events']+=1
        try:audit.verify_progress(spec,review,changed,s)
        except AssertionError:controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected progress mutation: '+name)
    required=audit.load('reports_v3/asr_v30/batch08/required_checks.json')
    assert required['status']=='PASS' and required['tests']==12 and required['included_in_regression_tests']==840
    assert [c['command'] for c in required['checks']]==['.venv/bin/python '+p for p in ['test_execution_v3.py','test_calendar_v3.py','test_safety.py']]
    for check,count in zip(required['checks'],[5,3,4]):
        assert check['exit_code']==0 and re.search(r'Ran '+str(count)+r' tests',check['output']) and '\nOK\n' in check['output']
    report=ROOT/'docs/asr-v30-source-terms-batch08-2026-11-11.md'
    links=[(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)',report.read_text())]
    assert len(controls)==49 and all(p.exists() or p==target for p in links)
    value=dict(status='PASS',source_registration_commit='0b6d8e7',source_result_freeze_commit=audit.FREEZE,independent_audit_commit=AUDIT_COMMIT,
        independent_audit_repeated=True,audit_source_matches_success_receipt=True,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118,previous_release_files_verified=165,frozen_new_files_verified=13,additional_tamper_controls=controls,
        regression_tests=840,direct_required_tests=12,direct_required_tests_included_in_840=True,
        associated_documents=20,readable_pdfs=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        cumulative_reviewed_events=198,remaining_unreviewed_events=18,issuer_complete_events=36,full_event_terms_remaining=180,full178_review_complete=False,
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
