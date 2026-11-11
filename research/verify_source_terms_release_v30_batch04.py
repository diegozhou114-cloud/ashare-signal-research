"""Verify batch04 publication and independently reject financial mutations."""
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
import audit_source_terms_v30_batch04 as audit

PUB=ROOT/'reports_v3/asr_v30/batch04'
AUDIT_COMMIT='272679d'


def run():
    target=PUB/'release_verification.json'
    if target.exists():raise ValueError('Do not overwrite publication evidence')
    receipt=audit.load('reports_v3/asr_v30/batch04/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch04.py')==receipt['audit_source_sha256']
    for p in ['audit_source_terms_v30_batch04.py','reports_v3/asr_v30/batch04/evidence_audit.json','reports_v3/asr_v30/batch04/required_checks.json']:
        assert (ROOT/p).read_bytes()==subprocess.check_output(['git','show',AUDIT_COMMIT+':'+p],cwd=ROOT)
    repeated=audit.audit();assert all(repeated[k]==v for k,v in receipt.items() if k!='audited_at')
    contract=audit.load('research/asr_v30_batch04_result_contract.json');base=contract['previous_release_commit']
    prior=json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT));current=audit.load('reports_v3/validation.json')
    assert all(current[k]==v for k,v in prior.items() if k!='latest_research')
    assert current['prior_latest_research_before_v30_batch04']==prior['latest_research']
    assert current['latest_research']=='asr_v30_remaining_source_terms_batch04'
    section=current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run']==691
    assert (section['batch_documents'],section['batch_readable_pdfs'],section['batch_unreadable_documents'])==(24,24,0)
    assert section['all_associated_documents_reviewed'] is True
    assert (section['cumulative_reviewed_events'],section['cumulative_unreviewed_events'])==(118,98)
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for p in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',base+':'+p],cwd=ROOT).decode();heading,body=before.split('\n\n',1)
        after=(ROOT/p).read_text();assert after.startswith(heading+'\n\n') and after.endswith(body),p
    review=audit.load('reports_v3/asr_v30/batch04/source_review.json')
    events={e['index']:e for e in review['events']};originals={e['index']:e for e in audit.load('reports_v3/asr_v30/batch04/visual_pack.json')}
    controls=[]

    def challenge(name,i,mutate):
        changed=deepcopy(events[i]);mutate(changed)
        try:audit.verify_semantics(changed,originals[i])
        except (AssertionError,ValueError,KeyError,TypeError):controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected mutation: '+name)

    challenge('known_cash_omitted',88,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('known_transfer_omitted',98,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('per10_cash_claimed_per_share',98,lambda e:e['fields']['gross_cash_per_share'].update(value='4.8',unit_shares=1))
    challenge('per10_transfer_claimed_per_share',99,lambda e:e['fields']['transfer_per_share'].update(value='4',unit_shares=1))
    challenge('literal_precision_rewritten',96,lambda e:e['fields']['gross_cash_per_share'].update(literal_amount='0.188'))
    challenge('unknown_bonus_filled_zero',93,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('generic_credit_called_exact_date',103,lambda e:e['fields'].update(share_credit_date_announced=deepcopy(e['fields']['first_trading_date_announced'])))
    challenge('listing_called_ex_date',93,lambda e:e['fields']['first_trading_date_announced'].update(value=e['ex_date']))
    challenge('payment_called_listing',98,lambda e:e['fields']['cash_pay_date_announced'].update(value=e['fields']['first_trading_date_announced']['value']))
    challenge('reference_cash_called_actual',98,lambda e:e['fields']['gross_cash_per_share'].update(value='0.47821'))
    challenge('reference_transfer_called_actual',106,lambda e:e['fields']['transfer_per_share'].update(value='0.3992'))
    challenge('reference_role_erased',99,lambda e:e['excluded_roles'][0].update(role='CURRENT_IMPLEMENTATION_ACTUAL'))
    challenge('insider_fraction_called_account_rounding',93,lambda e:e['allocation_rounding_evidence'].extend(e['excluded_roles'][0]['evidence']))
    challenge('notice_replaces_implementation',99,lambda e:e.update(implementation_source_id='1206319868'))
    challenge('convertible_called_stock_suspension',100,lambda e:e['excluded_roles'][0].update(role='STOCK_SUSPENSION'))
    challenge('derived_rates_called_direct',91,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))
    challenge('direct_rates_called_derived',104,lambda e:e['tax_terms'].update(final_rates_basis='DERIVED_TAXABLE_INCLUSION_TIMES_STATUTORY_RATE'))
    challenge('no_upfront_called_final_exemption',105,lambda e:e['tax_terms']['final_rates'].update(one_month_inclusive='0'))
    challenge('final_net_called_initial',100,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.416'))
    challenge('qfii_called_personal_initial',104,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.04184'))
    challenge('initial_literal_reformatted',91,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.8'))
    challenge('final_tax_bands_swapped',100,lambda e:e['tax_terms']['final_net_cash_per_share_announced'].update(one_month_inclusive='0.468'))
    challenge('capital_exemption_without_clause',99,lambda e:e['tax_terms']['capital_transfer_tax_evidence'].clear())
    challenge('capital_exemption_invented',98,lambda e:e['tax_terms'].update(capital_transfer_tax_status='NO_TAX_EXPLICIT_ISSUER_STATEMENT'))
    challenge('original_tax_used_after_correction',103,lambda e:e['tax_terms'].update(source_id='1208002176'))
    challenge('correction_chain_deleted',103,lambda e:e['source_corrections'].clear())
    challenge('original_amount_rewritten',103,lambda e:e['source_corrections'][0].update(original_literal='0.45'))
    challenge('corrected_connect_called_personal_initial',103,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.45'))
    challenge('correction_pit_certification_invented',103,lambda e:e['source_corrections'][0].update(correction_publication_time_verified=True))
    challenge('correction_applied_to_old_signal',103,lambda e:e['source_corrections'][0].update(applied_to_strategy_signal=True))
    challenge('partial_called_issuer_complete',99,lambda e:e.update(issuer_terms_complete=True,primary_terms_reviewed=True))
    challenge('source_called_strategy_certification',103,lambda e:e.update(full_strategy_replay_qualified=True))
    spec=audit.load('research/asr_v30_remaining_source_terms.json')
    progress=audit.load('reports_v3/asr_v30/batch04/term_review_progress.json');summary=audit.load('reports_v3/asr_v30/batch04/summary.json')
    for name in ['missing_unreviewed_row','earlier_batch_settlement_promoted','unreviewed_ratio_invented','summary_reviewed_count_inflated']:
        changed=deepcopy(progress);s=deepcopy(summary)
        if name=='missing_unreviewed_row':changed.pop(next(i for i,r in enumerate(changed) if r['review_state']=='UNREVIEWED'))
        if name=='earlier_batch_settlement_promoted':changed[0]['settlement_pass']=True
        if name=='unreviewed_ratio_invented':next(r for r in changed if r['review_state']=='UNREVIEWED')['source_verified_ratios']['bonus_per_share']='0'
        if name=='summary_reviewed_count_inflated':s['cumulative_reviewed_events']+=1
        try:audit.verify_progress(spec,review,changed,s)
        except AssertionError:controls.append(dict(control=name,rejected=True))
        else:raise AssertionError('Undetected progress mutation: '+name)
    required=audit.load('reports_v3/asr_v30/batch04/required_checks.json')
    assert required['status']=='PASS' and required['tests']==12 and required['included_in_regression_tests']==691
    assert [c['command'] for c in required['checks']]==['.venv/bin/python '+p for p in ['test_execution_v3.py','test_calendar_v3.py','test_safety.py']]
    for check,count in zip(required['checks'],[5,3,4]):
        assert check['exit_code']==0 and re.search(r'Ran '+str(count)+r' tests',check['output']) and '\nOK\n' in check['output']
    report=ROOT/'docs/asr-v30-source-terms-batch04-2026-11-11.md'
    links=[(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)',report.read_text())]
    assert len(controls)==36 and all(p.exists() or p==target for p in links)
    value=dict(status='PASS',source_registration_commit='0b6d8e7',source_result_freeze_commit=audit.FREEZE,independent_audit_commit=AUDIT_COMMIT,
        independent_audit_repeated=True,audit_source_matches_success_receipt=True,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118,previous_release_files_verified=71,frozen_new_files_verified=13,additional_tamper_controls=controls,
        regression_tests=691,direct_required_tests=12,direct_required_tests_included_in_691=True,
        associated_documents=24,readable_pdfs=24,unreadable_documents=0,all_associated_documents_reviewed=True,
        cumulative_reviewed_events=118,remaining_unreviewed_events=98,issuer_complete_events=8,full_event_terms_remaining=208,full178_review_complete=False,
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
