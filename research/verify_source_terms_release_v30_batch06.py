"""Check batch06 publication, preserved history and independent counterexamples."""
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
import audit_source_terms_v30_batch06 as audit

PUB=ROOT/'reports_v3/asr_v30/batch06'
AUDIT_COMMIT='eb9842a'


def run():
    target=PUB/'release_verification.json'
    if target.exists():raise ValueError('Do not overwrite publication evidence')
    receipt=audit.load('reports_v3/asr_v30/batch06/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch06.py')==receipt['audit_source_sha256']
    for p in ['audit_source_terms_v30_batch06.py','reports_v3/asr_v30/batch06/evidence_audit.json','reports_v3/asr_v30/batch06/required_checks.json']:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',AUDIT_COMMIT+':'+p],cwd=ROOT)
    repeated=audit.audit();assert all(repeated[k]==v for k,v in receipt.items() if k!='audited_at')
    base=receipt['previous_release_commit']
    prior=json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT));current=audit.load('reports_v3/validation.json')
    assert all(current[k]==v for k,v in prior.items() if k!='latest_research')
    assert current['prior_latest_research_before_v30_batch06']==prior['latest_research']
    assert current['latest_research']=='asr_v30_remaining_source_terms_batch06'
    section=current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run']==761
    assert (section['batch_documents'],section['batch_readable_pdfs'],section['batch_unreadable_documents'])==(20,20,0)
    assert section['all_associated_documents_reviewed'] is True
    assert (section['cumulative_reviewed_events'],section['cumulative_unreviewed_events'])==(158,58)
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',base+':'+p],cwd=ROOT).decode();heading,body=before.split('\n\n',1)
        after=(ROOT/p).read_text();assert after.startswith(heading+'\n\n') and after.endswith(body),p
    review=audit.load('reports_v3/asr_v30/batch06/source_review.json')
    events={e['index']:e for e in review['events']};originals={e['index']:e for e in audit.load('reports_v3/asr_v30/batch06/visual_pack.json')}
    controls=[]

    def challenge(name,i,mutate):
        changed=deepcopy(events[i]);mutate(changed)
        try:audit.verify_semantics(changed,originals[i])
        except (AssertionError,ValueError,KeyError,TypeError):controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected mutation: '+name)

    challenge('known_cash_omitted',136,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('per10_cash_claimed_per_share',142,lambda e:e['fields']['gross_cash_per_share'].update(value='1.50',unit_shares=1))
    challenge('final_precision_rewritten',135,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='0.19'))
    challenge('known_zero_omitted',153,lambda e:e['fields']['bonus_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('unknown_bonus_filled_zero',143,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('unknown_transfer_filled_zero',136,lambda e:e['fields']['transfer_per_share'].update(value='0'))
    challenge('calculated_initial_called_announced',132,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.10'))
    challenge('initial_precision_rewritten',140,lambda e:e['tax_terms']['initial_net_cash_announced_units'].update(literal_amount='0.30'))
    challenge('general_net_called_specific_initial',152,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.018',initial_net_cash_announced_units=dict(unit_shares=10,literal_amount='0.18')))
    challenge('qfii_called_personal_initial',133,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.09'))
    challenge('supplement_called_direct_rate',138,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))
    challenge('supplement_units_rewritten',153,lambda e:e['tax_terms']['supplement_announced_units'].update(unit_shares=1))
    challenge('supplement_precision_rewritten',142,lambda e:e['tax_terms']['supplement_announced_units']['literal_amounts'].update(one_month_inclusive='0.3'))
    challenge('supplement_called_dividend',146,lambda e:e['fields']['gross_cash_per_share'].update(value='0.44'))
    challenge('no_supplement_called_long_exemption',147,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))
    challenge('initial_five_percent_erased',152,lambda e:e['tax_terms'].update(initial_withholding_rate='0'))
    challenge('b_share_payment_called_a_share',133,lambda e:e['fields']['cash_pay_date_announced'].update(value='2023-07-04'))
    challenge('other_b_share_payment_called_a_share',148,lambda e:e['fields']['cash_pay_date_announced'].update(value='2016-07-11'))
    challenge('cross_page_payment_suffix_missing',136,lambda e:e['fields']['cash_pay_date_announced']['evidence'].pop())
    challenge('cash_payment_called_share_credit',142,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))
    challenge('reference_called_actual_cash',133,lambda e:e['fields']['gross_cash_per_share'].update(value='0.096988'))
    challenge('reference_role_erased',153,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))
    challenge('b_share_reference_called_a_cash',133,lambda e:e['excluded_roles'][1].update(role='A_SHARE_CASH'))
    challenge('fx_called_a_share_cash',148,lambda e:e['excluded_roles'][0].update(role='A_SHARE_CASH'))
    challenge('template_called_connect_eligibility',139,lambda e:e['excluded_roles'][0].update(role='VERIFIED_STOCK_CONNECT_ELIGIBILITY'))
    challenge('bonus_called_zero',144,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('wording_conflict_erased',144,lambda e:e.update(source_conflicts=[]))
    challenge('conflicted_credit_certified',144,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['cash_pay_date_announced'])))
    challenge('cash_only_denominator_40_percent',144,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.4',over_one_month_through_one_year_inclusive='0.2',over_one_year='0')))
    challenge('assumed_bonus_denominator_20_percent',144,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))
    challenge('unproven_bonus_tax_base',144,lambda e:e['tax_terms'].update(bonus_tax_basis_per_share='0.05'))
    challenge('unproven_transfer_tax_exemption',145,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX'))
    challenge('unproven_mixed_transfer_rates',145,lambda e:e['tax_terms'].update(final_rates=dict(one_month_inclusive='0.2',over_one_month_through_one_year_inclusive='0.1',over_one_year='0')))
    challenge('transfer_per10_called_per_share',145,lambda e:e['fields']['transfer_per_share'].update(value='4.000000',unit_shares=1))
    challenge('known_credit_date_omitted',145,lambda e:e['fields']['share_credit_date_announced'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('fractional_rounding_rule_erased',145,lambda e:e.update(allocation_rounding_evidence=[]))
    challenge('issuer_terms_called_real_settlement',153,lambda e:e.update(actual_tax_payment_verified=True))
    challenge('known_transfer_omitted',145,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    spec=audit.load('research/asr_v30_remaining_source_terms.json')
    progress=audit.load('reports_v3/asr_v30/batch06/term_review_progress.json');summary=audit.load('reports_v3/asr_v30/batch06/summary.json')
    for name in ['missing_unreviewed_row','earlier_batch_settlement_promoted','unreviewed_ratio_invented','summary_reviewed_count_inflated']:
        changed=deepcopy(progress);s=deepcopy(summary)
        if name=='missing_unreviewed_row':changed.pop(next(i for i,r in enumerate(changed) if r['review_state']=='UNREVIEWED'))
        if name=='earlier_batch_settlement_promoted':changed[0]['settlement_pass']=True
        if name=='unreviewed_ratio_invented':next(r for r in changed if r['review_state']=='UNREVIEWED')['source_verified_ratios']['bonus_per_share']='0'
        if name=='summary_reviewed_count_inflated':s['cumulative_reviewed_events']+=1
        try:audit.verify_progress(spec,review,changed,s)
        except AssertionError:controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected progress mutation: '+name)
    required=audit.load('reports_v3/asr_v30/batch06/required_checks.json')
    assert required['status']=='PASS' and required['tests']==12 and required['included_in_regression_tests']==761
    assert [c['command'] for c in required['checks']]==['.venv/bin/python '+p for p in ['test_execution_v3.py','test_calendar_v3.py','test_safety.py']]
    for check,count in zip(required['checks'],[5,3,4]):
        assert check['exit_code']==0 and re.search(r'Ran '+str(count)+r' tests',check['output']) and '\nOK\n' in check['output']
    report=ROOT/'docs/asr-v30-source-terms-batch06-2026-11-11.md'
    links=[(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)',report.read_text())]
    assert len(controls)==42 and all(p.exists() or p==target for p in links)
    value=dict(status='PASS',source_registration_commit='0b6d8e7',source_result_freeze_commit=audit.FREEZE,independent_audit_commit=AUDIT_COMMIT,
        independent_audit_repeated=True,audit_source_matches_success_receipt=True,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118,previous_release_files_verified=119,frozen_new_files_verified=15,additional_tamper_controls=controls,
        regression_tests=761,direct_required_tests=12,direct_required_tests_included_in_761=True,
        associated_documents=20,readable_pdfs=20,unreadable_documents=0,all_associated_documents_reviewed=True,
        cumulative_reviewed_events=158,remaining_unreviewed_events=58,issuer_complete_events=21,full_event_terms_remaining=195,full178_review_complete=False,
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
