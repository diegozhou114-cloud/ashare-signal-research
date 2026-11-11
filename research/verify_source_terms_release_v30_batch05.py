"""Check batch05 publication, preserved history and independent counterexamples."""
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
import audit_source_terms_v30_batch05 as audit

PUB=ROOT/'reports_v3/asr_v30/batch05'
AUDIT_COMMIT='42cac8e'


def run():
    target=PUB/'release_verification.json'
    if target.exists():raise ValueError('Do not overwrite publication evidence')
    receipt=audit.load('reports_v3/asr_v30/batch05/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch05.py')==receipt['audit_source_sha256']
    for p in ['audit_source_terms_v30_batch05.py','reports_v3/asr_v30/batch05/evidence_audit.json','reports_v3/asr_v30/batch05/required_checks.json']:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',AUDIT_COMMIT+':'+p],cwd=ROOT)
    repeated=audit.audit();assert all(repeated[k]==v for k,v in receipt.items() if k!='audited_at')
    base=receipt['previous_release_commit']
    prior=json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT));current=audit.load('reports_v3/validation.json')
    assert all(current[k]==v for k,v in prior.items() if k!='latest_research')
    assert current['prior_latest_research_before_v30_batch05']==prior['latest_research']
    assert current['latest_research']=='asr_v30_remaining_source_terms_batch05'
    section=current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run']==723
    assert (section['batch_documents'],section['batch_readable_pdfs'],section['batch_unreadable_documents'])==(26,26,0)
    assert section['all_associated_documents_reviewed'] is True
    assert (section['cumulative_reviewed_events'],section['cumulative_unreviewed_events'])==(138,78)
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',base+':'+p],cwd=ROOT).decode();heading,body=before.split('\n\n',1)
        after=(ROOT/p).read_text();assert after.startswith(heading+'\n\n') and after.endswith(body),p
    review=audit.load('reports_v3/asr_v30/batch05/source_review.json')
    events={e['index']:e for e in review['events']};originals={e['index']:e for e in audit.load('reports_v3/asr_v30/batch05/visual_pack.json')}
    controls=[]

    def challenge(name,i,mutate):
        changed=deepcopy(events[i]);mutate(changed)
        try:audit.verify_semantics(changed,originals[i])
        except (AssertionError,ValueError,KeyError,TypeError):controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected mutation: '+name)

    challenge('known_cash_omitted',131,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('per10_cash_claimed_per_share',111,lambda e:e['fields']['gross_cash_per_share'].update(value='1.450',unit_shares=1))
    challenge('final_precision_rewritten',127,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='0.50'))
    challenge('known_zero_omitted',116,lambda e:e['fields']['bonus_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('unknown_bonus_filled_zero',126,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('supplement_called_direct_final_rate',112,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))
    challenge('direct_rate_called_derived',109,lambda e:e['tax_terms'].update(final_rates_basis='DERIVED_FROM_INITIAL_WITHHOLDING_PLUS_ANNOUNCED_SUPPLEMENT'))
    challenge('per10_supplement_called_per_share',131,lambda e:e['tax_terms']['supplement_per_share_announced'].update(one_month_inclusive='4.102'))
    challenge('supplement_units_rewritten',112,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))
    challenge('supplement_precision_rewritten',127,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.1'))
    challenge('initial_precision_rewritten',129,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='4.275'))
    challenge('qfii_called_personal_initial',111,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.1305'))
    challenge('calculated_initial_called_announced',108,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.10'))
    challenge('initial_five_percent_erased',115,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))
    challenge('no_supplement_called_final_exemption',129,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))
    challenge('supplement_bands_swapped',121,lambda e:e['tax_terms']['supplement_per_share_announced'].update(one_month_inclusive='0.005'))
    challenge('zero_upfront_called_zero_final',125,lambda e:e['tax_terms']['final_rates'].update(one_month_inclusive='0'))
    challenge('b_share_payment_called_a_share',115,lambda e:e['fields']['cash_pay_date_announced'].update(value='2015-06-09'))
    challenge('second_b_share_payment_called_a_share',125,lambda e:e['fields']['cash_pay_date_announced'].update(value='2022-07-12'))
    challenge('cash_payment_called_share_credit',118,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))
    challenge('reference_called_actual_cash',122,lambda e:e['fields']['gross_cash_per_share'].update(value='0.1689969'))
    challenge('same_rounded_reference_role_erased',109,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))
    challenge('conversion_price_called_dividend',111,lambda e:e['fields']['gross_cash_per_share'].update(value='11.63'))
    challenge('convertible_stop_called_stock_suspension',122,lambda e:e['excluded_roles'][1].update(role='STOCK_SUSPENSION'))
    challenge('cancelled_ownership_report_called_dividend_correction',123,lambda e:e['excluded_roles'][0].update(role='DIVIDEND_CORRECTION'))
    challenge('ownership_supplement_applied_as_dividend_correction',123,lambda e:e['source_corrections'].append(dict(kind='DIVIDEND_CORRECTION')))
    challenge('buyback_cap_called_execution',127,lambda e:e['excluded_roles'][0].update(role='ACCOUNT_EXECUTION'))
    challenge('supplement_replaces_implementation',115,lambda e:e.update(implementation_source_id='1201127605'))
    challenge('earlier_zero_promotes_current_event',110,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))
    challenge('partial_zero_promotes_current_event',126,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))
    challenge('issuer_terms_called_real_settlement',109,lambda e:e.update(actual_tax_payment_verified=True))
    challenge('issuer_terms_called_strategy_certification',109,lambda e:e.update(full_strategy_replay_qualified=True))
    spec=audit.load('research/asr_v30_remaining_source_terms.json')
    progress=audit.load('reports_v3/asr_v30/batch05/term_review_progress.json');summary=audit.load('reports_v3/asr_v30/batch05/summary.json')
    for name in ['missing_unreviewed_row','earlier_batch_settlement_promoted','unreviewed_ratio_invented','summary_reviewed_count_inflated']:
        changed=deepcopy(progress);s=deepcopy(summary)
        if name=='missing_unreviewed_row':changed.pop(next(i for i,r in enumerate(changed) if r['review_state']=='UNREVIEWED'))
        if name=='earlier_batch_settlement_promoted':changed[0]['settlement_pass']=True
        if name=='unreviewed_ratio_invented':next(r for r in changed if r['review_state']=='UNREVIEWED')['source_verified_ratios']['bonus_per_share']='0'
        if name=='summary_reviewed_count_inflated':s['cumulative_reviewed_events']+=1
        try:audit.verify_progress(spec,review,changed,s)
        except AssertionError:controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected progress mutation: '+name)
    required=audit.load('reports_v3/asr_v30/batch05/required_checks.json')
    assert required['status']=='PASS' and required['tests']==12 and required['included_in_regression_tests']==723
    assert [c['command'] for c in required['checks']]==['.venv/bin/python '+p for p in ['test_execution_v3.py','test_calendar_v3.py','test_safety.py']]
    for check,count in zip(required['checks'],[5,3,4]):
        assert check['exit_code']==0 and re.search(r'Ran '+str(count)+r' tests',check['output']) and '\nOK\n' in check['output']
    report=ROOT/'docs/asr-v30-source-terms-batch05-2026-11-11.md'
    links=[(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)',report.read_text())]
    assert len(controls)==36 and all(p.exists() or p==target for p in links)
    value=dict(status='PASS',source_registration_commit='0b6d8e7',source_result_freeze_commit=audit.FREEZE,independent_audit_commit=AUDIT_COMMIT,
        independent_audit_repeated=True,audit_source_matches_success_receipt=True,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118,previous_release_files_verified=95,frozen_new_files_verified=16,additional_tamper_controls=controls,
        regression_tests=723,direct_required_tests=12,direct_required_tests_included_in_723=True,
        associated_documents=26,readable_pdfs=26,unreadable_documents=0,all_associated_documents_reviewed=True,
        cumulative_reviewed_events=138,remaining_unreviewed_events=78,issuer_complete_events=15,full_event_terms_remaining=201,full178_review_complete=False,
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
