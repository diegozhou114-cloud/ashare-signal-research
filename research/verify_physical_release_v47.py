"""Verify frozen publication agrees with source audits and all account outputs."""
from decimal import Decimal as D, ROUND_FLOOR, ROUND_CEILING
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v47'
REPORT = 'docs/asr-v47-official-source-common-replay-2026-11-13.md'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def run(commit):
    names = [REPORT,'MODEL_STATUS.md','CHANGELOG.md','README.md','reports_v3/fix_log.md',
             'reports_v3/asr_v47/publication_contract.json','research/asr_v48_next_step_protocol.json']
    hashes = {}
    for name in names:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
        hashes[name] = sha(ROOT/name)
    c = saved('reports_v3/asr_v47/publication_contract.json')
    s = saved('reports_v3/asr_v47/summary.json')
    audit = saved('reports_v3/asr_v47/verification.json')
    assert c['status'] == s['status'] == 'PAPER_ONLY_BLOCKED' and audit['status'] == 'PASS'
    assert c['qualified_win_rate'] is s['qualified_win_rate'] is s['whole_history_net_metrics'] is None
    for key in ['model_retrained','parameter_search','actual_broker_reconciled','strict_pit_qualified','live_trading_approved']:
        assert s[key] is False
    assert s['unchanged_executor'] and s['v37_policy_preserved'] and s['full_old_12_account_parity']
    plan = saved('research/asr_v47_replay_plan.json')
    for group in [s['output_sha256'],s['implementation_sha256'],plan['input_sha256']]:
        for name,h in group.items():
            assert sha(ROOT/name) == h,name
    for revision,name in [('216aac1','research/asr_v47_primary_batch.json'),
                          ('8414f29','reports_v3/asr_v47/source_review.json'),
                          ('4d4f8df','research/asr_v47_replay_plan.json'),
                          ('4d4f8df','run_asr_physical_v47.py'),
                          ('4d4f8df','physical_replay_v45.py'),('4d4f8df','transfer_settlement_v45.py')]:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show',revision+':'+name],cwd=ROOT)
        subprocess.run(['git','merge-base','--is-ancestor',revision,commit],cwd=ROOT,check=True)
    assert s['source_review_commit'].startswith(c['source_review_commit'])
    assert s['replay_plan_commit'].startswith(c['replay_plan_commit'])
    source = saved('reports_v3/asr_v47/source_verification.json')
    assert source['source_review_sha256'] == sha(PUB/'source_review.json')
    assert (source['primary_documents'],source['pages_reextracted'],source['new_visual_pages'],
            source['exact_prior_review_pages'],source['scanned_visual_only_pages']) == (31,83,71,12,1)
    assert source['exact_references_verified'] == c['exact_references'] == 672
    assert source['unknown_fields_preserved'] == c['unknown_source_fields'] == 127
    assert source['usable_primary_date_sets'] == s['primary_record_dates_overlaid'] == 24
    assert s['primary_record_dates_added'] == c['new_primary_date_flags'] == 22
    assert not source['settlement_candidates'] and (s['pure_cash_adapter_events'],s['mixed_adapter_events']) == (80,9)
    assert (ROOT/'data_research/asr_v46/added_events.json').read_bytes() == (ROOT/'data_research/asr_v47/added_events.json').read_bytes()
    official = saved('reports_v3/asr_v47/official_search/verification.json')
    assert official['http_requests'] == 23 and official['http_status_counts'] == {'200':19,'404':4}
    assert official['directory_rows'] == 41 and not official['resolved_persistent_blockers']
    assert official['real_pdf_responses'] == 2 and not official['pdf_url_returned_challenge']['pdf_evidence_accepted']
    assert s['network_requests'] == 94 and s['failed_network_requests'] == 4
    tests = saved('reports_v3/asr_v47/test_results.json')
    assert tests['status'] == 'PASS' and tests['tests'] == c['tests'] == 149
    assert tests['output_sha256'] == sha(PUB/'test_log.txt')
    for name in ['old_executor_parity','execution_causality']:
        check = saved('reports_v3/asr_v47/'+name+'.json')
        assert check['status'] == 'PASS' and len(check['accounts']) == 12
    assert check['cutoff'] == c['future_perturbation_cutoff'] == '2013-06-21'
    assert audit['totals'] == c['totals'] == dict(known_days=1119,fills=5923,candidates=126639,
        claims=28,paid_claims=25,mixed_credits=12,tax_disposals=21,tax_debits=21,tax_paid_cny='685.20')
    assert audit['full_calendar_rows'] == 40200 and audit['old_outputs_unchanged'] == 83
    assert audit['historical_weights_unchanged'] == 56 and audit['bundle_unchanged']
    assert len(s['accounts']) == 12 and all(a['known_calendar_rows'] == c['known_days_per_strategy'][a['strategy']] for a in s['accounts'])
    assert c['known_days_per_strategy'] == dict(asr=91,ridge=87,tsp_reversal_adapted=103,tsp_volume_adapted=92)
    before = ROOT/'reports_v3/asr_v46/historical_claim_lifecycle.csv'
    assert before.read_bytes() == (PUB/'historical_claim_lifecycle.csv').read_bytes()
    transitions = saved('reports_v3/asr_v47/claim_transitions.json')
    assert transitions['status'] == 'PASS' and transitions['prior_claims'] == 28 and not transitions['transitions']
    exposures = pd.read_csv(PUB/'reviewed_event_exposures.csv',dtype=str).fillna('')
    assert len(exposures) == 336 and exposures.claim_state.value_counts().to_dict() == dict(ACCOUNT_UNRESOLVED=255,NO_ENTITLEMENT_ZERO_RECORD_HOLDING=81)
    assert exposures.loc[exposures.claim_state.eq('ACCOUNT_UNRESOLVED'),'physical_qty'].eq('').all()
    net = saved('reports_v3/asr_v47/retained_asr_netting_path.json')
    assert [a['pending_tax_reserve_cny'] for a in net['accounts']] == ['16.60','13.60','13.60']
    assert all(a['current_as_of'] == '2013-05-24' and a['net_pnl_cny'] is None for a in net['accounts'])
    next_step = saved(c['next_protocol'])
    assert not next_step['scenario_replay_run'] and not next_step['new_pnl_computed']
    for name,h in next_step['input_sha256'].items():
        assert sha(ROOT/name) == h,name
    for a in next_step['scope']['accounts']:
        x = D(a['observed_partial_session_old_shares'])*D(a['literal_transfer_ratio'])
        assert x == D(a['theoretical_transfer_shares'])
        assert a['conservative_integer_alternatives'] == sorted({int(x.to_integral_value(rounding=m)) for m in [ROUND_FLOOR,ROUND_CEILING]})
        assert not a['actual_allocation_verified'] and a['probabilities'] is None and not a['scenario_replayed']
    links = 0
    for name in names[:5]:
        text = (ROOT/name).read_text()
        current = text if name == REPORT else text.split('## ')[0 if name == 'README.md' else 1]
        assert 'v47' in current and 'PAPER_ONLY_BLOCKED' in current
        for target in re.findall(r'\]\(([^)]+)\)',current):
            if '://' not in target and not target.startswith('#'):
                assert ((ROOT/name).parent/target.split('#')[0]).exists(),(name,target)
                links += 1
    result = dict(status='PASS',frozen_results_commit=commit,frozen_file_sha256=hashes,
        tests=149,known_account_days=1119,fills=5923,full_calendar_rows=40200,full_candidates=126639,
        historical_claims=28,prior_claims_and_states_preserved=True,source_gaps_preserved=True,
        publication_local_links_checked=links,next_scenario_pnl_run=False,new_pnl_in_release_check=False,
        actual_broker_reconciled=False,qualified_win_rate=None)
    with (PUB/'release_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS frozen v47 publication; source/12 accounts/28 prior claims/next-step scope agree')


if __name__ == '__main__':
    run(sys.argv[1])
