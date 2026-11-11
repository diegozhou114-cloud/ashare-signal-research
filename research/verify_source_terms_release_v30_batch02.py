"""Preserve published history and challenge independent batch02 semantics."""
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
import audit_source_terms_v30_batch02 as audit

PUB = ROOT/'reports_v3/asr_v30/batch02'


def run():
    target = PUB/'release_verification.json'
    if target.exists(): raise ValueError('Do not overwrite publication evidence')
    receipt = audit.load('reports_v3/asr_v30/batch02/evidence_audit.json')
    assert audit.sha(ROOT/'audit_source_terms_v30_batch02.py') == receipt['audit_source_sha256']
    assert (ROOT/'audit_source_terms_v30_batch02.py').read_bytes() == subprocess.check_output(['git','show','215745b:audit_source_terms_v30_batch02.py'],cwd=ROOT)
    repeated = audit.audit()
    assert all(repeated[k] == v for k,v in receipt.items() if k != 'audited_at')
    contract = audit.load('research/asr_v30_batch02_result_contract.json')
    base = contract['previous_release_commit']
    prior = json.loads(subprocess.check_output(['git','show',base+':reports_v3/validation.json'],cwd=ROOT))
    current = audit.load('reports_v3/validation.json')
    assert all(current[k] == v for k,v in prior.items() if k != 'latest_research')
    assert current['prior_latest_research_before_v30_batch02'] == prior['latest_research']
    assert current['latest_research'] == 'asr_v30_remaining_source_terms_batch02'
    section = current[current['latest_research']]
    assert section['independent_source_semantics_and_progress_verified'] is True and section['tests_run'] == 630
    assert section['qualified_win_rate'] is None and section['model_retrained'] is section['new_market_backtest'] is False
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before = subprocess.check_output(['git','show',base+':'+name],cwd=ROOT).decode()
        heading,body = before.split('\n\n',1); after = (ROOT/name).read_text()
        assert after.startswith(heading+'\n\n') and after.endswith(body),name
    review = audit.load('reports_v3/asr_v30/batch02/source_review.json')
    events = {e['index']:e for e in review['events']}
    originals = {e['index']:e for e in audit.load('reports_v3/asr_v30/batch02/visual_pack.json')}
    controls = []

    def challenge(name,i,mutate):
        event = deepcopy(events[i]); mutate(event)
        try: audit.verify_semantics(event,originals[i])
        except (AssertionError,ValueError,KeyError,TypeError): controls.append(dict(control=name,rejected=True))
        else: raise AssertionError('Undetected financial mutation: '+name)

    challenge('known_cash_omitted',43,lambda e:e['fields']['gross_cash_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('known_transfer_omitted',43,lambda e:e['fields']['transfer_per_share'].update(value=None,status='UNKNOWN',evidence=[]))
    challenge('shared_per10_unit_changed',43,lambda e:e['fields']['transfer_per_share'].update(value='10',unit_shares=1))
    challenge('unknown_bonus_filled_zero',45,lambda e:e['fields']['bonus_per_share'].update(value='0'))
    challenge('b_cash_substitutes_a_cash',47,lambda e:e['fields']['gross_cash_per_share'].update(value='0.147119'))
    challenge('b_payment_substitutes_a_payment',56,lambda e:e['fields']['cash_pay_date_announced'].update(value='2018-06-29'))
    challenge('virtual_reference_replaces_actual_cash',53,lambda e:e['fields']['gross_cash_per_share'].update(value='0.0992'))
    challenge('mixed_bonus_cash_times95',50,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.057'))
    challenge('legacy_long_tax_exempted',49,lambda e:e['tax_terms']['final_rates'].update(over_one_year='0'))
    challenge('missing_final_tax_filled_from_policy',44,lambda e:e['tax_terms'].update(final_rates=deepcopy(events[43]['tax_terms']['final_rates'])))
    challenge('derived_final_tax_relabelled_literal',46,lambda e:e['tax_terms'].update(final_rates_basis='EXPLICIT_ANNOUNCED_FINAL_TAX_RATES'))
    challenge('institutional_cash_claimed_personal_literal',47,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='1.00'))
    challenge('final_net_substituted_for_initial_cash',62,lambda e:e['tax_terms'].update(initial_net_cash_per_share_announced='0.02'))
    challenge('per_share_supplement_divided_by10',55,lambda e:e['tax_terms']['supplement_per_share_announced'].update(one_month_inclusive='0.01'))
    challenge('announced_credit_corrected_to_ex_date',44,lambda e:e['fields']['share_credit_date_announced'].update(value=e['ex_date']))
    challenge('source_review_qualifies_strategy',48,lambda e:e.update(full_strategy_replay_qualified=True))
    spec = audit.load('research/asr_v30_remaining_source_terms.json')
    progress = audit.load('reports_v3/asr_v30/batch02/term_review_progress.json'); summary = audit.load('reports_v3/asr_v30/batch02/summary.json')
    for name in ['missing_unreviewed_row','earlier_batch_settlement_promoted','unreviewed_ratio_invented','summary_reviewed_count_inflated']:
        changed = deepcopy(progress); changed_summary = deepcopy(summary)
        if name == 'missing_unreviewed_row': changed.pop(next(i for i,r in enumerate(changed) if r['review_state'] == 'UNREVIEWED'))
        if name == 'earlier_batch_settlement_promoted': changed[0]['settlement_pass'] = True
        if name == 'unreviewed_ratio_invented': next(r for r in changed if r['review_state'] == 'UNREVIEWED')['source_verified_ratios']['bonus_per_share'] = '0'
        if name == 'summary_reviewed_count_inflated': changed_summary['cumulative_reviewed_events'] += 1
        try: audit.verify_progress(spec,review,changed,changed_summary)
        except AssertionError: controls.append(dict(control=name,rejected=True))
        else: raise AssertionError('Undetected progress mutation: '+name)
    required = audit.load('reports_v3/asr_v30/batch02/required_checks.json')
    assert required['status'] == 'PASS' and required['tests'] == 12 and required['included_in_regression_tests'] == 630
    assert [c['command'] for c in required['checks']] == ['.venv/bin/python '+f for f in ['test_execution_v3.py','test_calendar_v3.py','test_safety.py']]
    for check,count in zip(required['checks'],[5,3,4]):
        assert check['exit_code'] == 0 and re.search(r'Ran '+str(count)+r' tests',check['output']) and '\nOK\n' in check['output']
    report = ROOT/'docs/asr-v30-source-terms-batch02-2026-11-11.md'
    linked = [(report.parent/p).resolve() for p in re.findall(r'\]\(([^)]+)\)',report.read_text())]
    assert all(p.exists() or p == target for p in linked) and len(controls) == 20
    value = dict(status='PASS',source_registration_commit='0b6d8e7',source_result_freeze_commit=audit.FREEZE,independent_audit_commit='215745b',
        independent_audit_repeated=True,audit_source_matches_success_receipt=True,prior_validation_sections_unchanged=True,prior_markdown_bodies_unchanged=True,
        frozen_old_files_verified=2118,previous_release_files_verified=23,frozen_new_files_verified=13,additional_tamper_controls=controls,
        regression_tests=630,direct_required_tests=12,direct_required_tests_included_in_630=True,full178_review_complete=False,
        cumulative_reviewed_events=78,remaining_unreviewed_events=138,issuer_complete_events=5,full_event_terms_remaining=211,
        new_settlement_passes=0,real_settlement_error_cny=None,qualified_win_rate=None,
        source_script_sha256=audit.sha(Path(__file__)),report_sha256=audit.sha(report),audit_receipt_sha256=audit.sha(PUB/'evidence_audit.json'),
        required_status_sha256={n:audit.sha(ROOT/n) for n in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md','reports_v3/validation.json']})
    with target.open('x') as f: json.dump(value,f,ensure_ascii=False,indent=2);f.write('\n')
    assert all(p.exists() for p in linked)
    print(value)


if __name__ == '__main__':
    try: run()
    except Exception:
        with (PUB/('release_failure_'+str(time.time_ns())+'.json')).open('x') as f:
            json.dump(dict(traceback=traceback.format_exc(),source_script_sha256=audit.sha(Path(__file__))),f,ensure_ascii=False,indent=2);f.write('\n')
        raise
