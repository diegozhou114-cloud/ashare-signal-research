"""Check batch09 publication, preserved history and independent counterexamples."""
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
import audit_source_terms_v30_batch09 as audit

PUB=ROOT/'reports_v3/asr_v30/batch09'
AUDIT_COMMIT='5d03d6d'


def run():
    target=PUB/'release_verification.json'
    if target.exists():raise ValueError('Do not overwrite publication evidence')
    receipt=audit.load('reports_v3/asr_v30/batch09/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch09.py')==receipt['audit_source_sha256']
    for p in ['audit_source_terms_v30_batch09.py','reports_v3/asr_v30/batch09/evidence_audit.json','reports_v3/asr_v30/batch09/required_checks.json']:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',AUDIT_COMMIT+':'+p],cwd=ROOT)
    repeated=audit.audit();assert all(repeated[k]==v for k,v in receipt.items() if k!='audited_at')
    base=receipt['previous_release_commit']
    prior=json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT));current=audit.load('reports_v3/validation.json')
    assert all(current[k]==v for k,v in prior.items() if k!='latest_research')
    assert current['prior_latest_research_before_v30_batch09']==prior['latest_research']
    assert current['latest_research']=='asr_v30_remaining_source_terms_batch09'
    section=current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run']==880
    assert (section['batch_documents'],section['batch_readable_pdfs'],section['batch_unreadable_documents'])==(20,20,0)
    assert section['all_associated_documents_reviewed'] is True
    assert (section['cumulative_reviewed_events'],section['cumulative_unreviewed_events'])==(216,0)
    assert section['initial_traversal_only'] is True and section['all_event_terms_complete'] is False
    assert section['full_event_terms_remaining']==171
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',base+':'+p],cwd=ROOT).decode();heading,body=before.split('\n\n',1)
        after=(ROOT/p).read_text();assert after.startswith(heading+'\n\n') and after.endswith(body),p
    review=audit.load('reports_v3/asr_v30/batch09/source_review.json')
    events={e['index']:e for e in review['events']};originals={e['index']:e for e in audit.load('reports_v3/asr_v30/batch09/visual_pack.json')}
    controls=[]

    def challenge(name,i,mutate):
        changed=deepcopy(events[i]);mutate(changed)
        try:audit.verify_semantics(changed,originals[i])
        except (AssertionError,ValueError,KeyError,TypeError):controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected mutation: '+name)

    challenge('known_cash_omitted',201,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('per10_cash_called_per_share',214,lambda e:e['fields']['gross_cash_per_share'].update(value='37.000000',unit_shares=1))
    challenge('final_cash_precision_rewritten',200,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='0.40'))
    challenge('final_transfer_precision_rewritten',214,lambda e:e['fields']['transfer_per_share'].update(literal_amount='4.9'))
    challenge('known_zero_omitted',195,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('missing_zero_invented',200,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('mixed_explicit_bonus_zero_omitted',214,lambda e:e['fields']['bonus_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('unannounced_personal_initial_synthesized',196,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.6'))
    challenge('initial_literal_precision_rewritten',199,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='5.70'))
    challenge('other_investor_net_corrected_by_guess',196,lambda e:e['excluded_roles'][0].update(value='5.4'))
    challenge('other_investor_net_called_personal',196,lambda e:e['excluded_roles'][0].update(role='PERSONAL_INITIAL_NET_CASH'))
    challenge('supplement_called_direct_final_rate',203,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))
    challenge('supplement_precision_rewritten',209,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.20'))
    challenge('supplement_units_rewritten',210,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))
    challenge('initial_five_percent_erased',198,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))
    challenge('capital_transfer_tax_assumed_exempt',214,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX'))
    challenge('mixed_transfer_final_rates_invented',213,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))
    challenge('other_period_date_called_payment',211,lambda e:e['fields']['cash_pay_date_announced'].update(value='2026-05-28'))
    challenge('other_period_dividend_called_current_cash',211,lambda e:e['fields']['gross_cash_per_share'].update(value='0.12',literal_amount='1.20'))
    challenge('supplementary_called_implementation',211,lambda e:e.update(implementation_source_id='1225466697'))
    challenge('asset_purchase_price_called_execution',211,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_EXECUTION'))
    challenge('reference_called_actual_cash',195,lambda e:e['fields']['gross_cash_per_share'].update(value='0.0984427'))
    challenge('reference_role_erased',211,lambda e:e['excluded_roles'][2].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))
    challenge('cash_date_called_unproven_share_credit',200,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))
    challenge('employee_unlock_called_dividend_share_listing',213,lambda e:e['fields']['first_trading_date_announced'].update(value='2019-06-21'))
    challenge('employee_unlock_called_current_allocation',213,lambda e:e['excluded_roles'][2].update(role='ACCOUNT_ALLOCATION'))
    challenge('known_share_credit_omitted',205,lambda e:e['fields']['share_credit_date_announced'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('supplementary_document_dropped',211,lambda e:e['documents'].pop(0))
    challenge('unlock_document_dropped',213,lambda e:e['documents'].pop(0))
    challenge('total_capital_conflict_erased',197,lambda e:e.update(source_conflicts=[]))
    challenge('total_capital_conflict_resolved_by_guess',197,lambda e:e['source_conflicts'][0].update(values=['560,906,569','560,906,569'],resolved=True))
    challenge('restricted_self_payment_called_ordinary_account',209,lambda e:e['excluded_roles'][0].update(role='ORDINARY_ACCOUNT_DIVIDEND'))
    challenge('convertible_price_called_execution',197,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_EXECUTION'))
    challenge('eps_denominator_called_account_allocation',198,lambda e:e['excluded_roles'][0].update(role='ACCOUNT_ALLOCATION'))
    for fragment in [0,1]:
        challenge('cross_page_rounding_fragment_'+str(fragment)+'_missing',214,lambda e:e['allocation_rounding_evidence'].pop(fragment))
    challenge('fractional_rule_erased',213,lambda e:e.update(allocation_rounding_evidence=[]))
    challenge('table_rounding_called_custody_rule',214,lambda e:e['excluded_roles'][2].update(role='ACCOUNT_ALLOCATION_ROUNDING'))
    challenge('employee_cancellation_called_custody_allocation',214,lambda e:e['excluded_roles'][1].update(role='ACCOUNT_ALLOCATION'))
    challenge('per10_transfer_called_per_share',215,lambda e:e['fields']['transfer_per_share'].update(value='5',unit_shares=1))
    for flag in ['actual_tax_payment_verified','books_posted','new_pnl_computed','full_strategy_replay_qualified','actual_account_allocation_verified']:
        challenge('issuer_terms_promoted_'+flag,211,lambda e:e.update({flag:True}))
    spec=audit.load('research/asr_v30_remaining_source_terms.json')
    progress=audit.load('reports_v3/asr_v30/batch09/term_review_progress.json');summary=audit.load('reports_v3/asr_v30/batch09/summary.json')
    for name in ['missing_partial_row','earlier_batch_settlement_promoted','partial_ratio_invented','summary_reviewed_count_inflated','traversal_called_complete_terms','unproven_win_rate_published']:
        changed=deepcopy(progress);s=deepcopy(summary)
        if name=='missing_partial_row':changed.pop(next(i for i,r in enumerate(changed) if r['review_state']=='PARTIAL_SOURCE_FIELDS'))
        if name=='earlier_batch_settlement_promoted':changed[0]['settlement_pass']=True
        if name=='partial_ratio_invented':next(r for r in changed if r['review_state']=='PARTIAL_SOURCE_FIELDS' and r['source_verified_ratios']['bonus_per_share'] is None)['source_verified_ratios']['bonus_per_share']='0'
        if name=='summary_reviewed_count_inflated':s['cumulative_reviewed_events']+=1
        if name=='traversal_called_complete_terms':s['full_event_terms_remaining']=0
        if name=='unproven_win_rate_published':s['qualified_win_rate']=0.6
        try:audit.verify_progress(spec,review,changed,s)
        except AssertionError:controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected progress mutation: '+name)
    required=audit.load('reports_v3/asr_v30/batch09/required_checks.json')
    assert required['status']=='PASS' and required['tests']==12 and required['included_in_regression_tests']==880
    assert [c['command'] for c in required['checks']]==['.venv/bin/python '+p for p in ['test_execution_v3.py','test_calendar_v3.py','test_safety.py']]
    for check,count in zip(required['checks'],[5,3,4]):
        assert check['exit_code']==0 and re.search(r'Ran '+str(count)+r' tests',check['output']) and '\nOK\n' in check['output']
    report=ROOT/'docs/asr-v30-source-terms-batch09-2026-11-11.md'
    links=[(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)',report.read_text())]
    assert len(controls)==51 and all(p.exists() or p==target for p in links)
    value=dict(status='PASS',source_registration_commit='0b6d8e7',source_result_freeze_commit=audit.FREEZE,independent_audit_commit=AUDIT_COMMIT,
        independent_audit_repeated=True,audit_source_matches_success_receipt=True,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118,previous_release_files_verified=186,frozen_new_files_verified=17,additional_tamper_controls=controls,
        regression_tests=880,direct_required_tests=12,direct_required_tests_included_in_880=True,
        associated_documents=20,readable_pdfs=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        cumulative_reviewed_events=216,remaining_unreviewed_events=0,issuer_complete_events=45,full_event_terms_remaining=171,full178_review_complete=True,initial_traversal_only=True,all_event_terms_complete=False,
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
