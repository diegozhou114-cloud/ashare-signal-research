"""Check frozen publication, source/plan provenance, and retained ledger paths."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASE = '1295dff'
PUB = ROOT/'reports_v3/asr_v44'
REPORT = 'docs/asr-v44-cash-transfer-common-replay-2026-11-12.md'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def git_bytes(commit, name):
    return subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)


def run(frozen):
    frozen = subprocess.check_output(['git','rev-parse',frozen],cwd=ROOT,text=True).strip()
    names = subprocess.check_output(['git','diff','--name-only',BASE,frozen],cwd=ROOT,text=True).splitlines()
    hashes = {}
    for name in names:
        assert (ROOT/name).read_bytes() == git_bytes(frozen,name), name
        hashes[name] = sha(ROOT/name)
    old = json.loads(git_bytes(BASE,'reports_v3/validation.json'))
    new = saved('reports_v3/validation.json')
    for key,value in old.items():
        if key != 'latest_research':
            assert new[key] == value, key
    assert new['prior_latest_research_before_v44'] == old['latest_research']
    assert new['latest_research'] == 'asr_v44_cash_transfer_common_replay'
    current = new[new['latest_research']]
    s, audit = saved('reports_v3/asr_v44/summary.json'), saved('reports_v3/asr_v44/verification.json')
    assert current['status'] == s['status'] == 'PAPER_ONLY_BLOCKED' and audit['status'] == 'PASS'
    for key in ['qualified_win_rate','whole_history_net_metrics']:
        assert current[key] is s[key] is None
    for key in ['model_retrained','parameter_search','strict_pit_qualified','live_trading_approved']:
        assert current[key] is s[key] is False
    assert not current['full_common_replay_complete'] and not s['unchanged_executor'] and s['v37_policy_preserved']
    for commit,name in [('8b64903','research/asr_v44_primary_batch.json'),
                        ('d26e450','research/asr_v44_domain_extension.json'),
                        ('d26e450','reports_v3/asr_v44/source_review.json'),
                        (BASE,'research/asr_v44_replay_plan.json'),
                        (BASE,'physical_replay_v44.py'),(BASE,'transfer_settlement_v44.py'),
                        (BASE,'run_asr_physical_v44.py')]:
        assert git_bytes(commit,name) == (ROOT/name).read_bytes(), name
        subprocess.run(['git','merge-base','--is-ancestor',commit,frozen],cwd=ROOT,check=True)
    assert s['registration_commit'] == current['registration_commit'] == '8b64903'
    assert s['source_review_commit'] == current['source_review_and_domain_commit'] == 'd26e450'
    assert current['replay_plan_commit'] == current['implementation_commit'] == BASE
    assert s['replay_plan_commit'].startswith(BASE)
    plan = saved('research/asr_v44_replay_plan.json')
    for group in [s['implementation_sha256'],s['output_sha256'],plan['input_sha256']]:
        for name,value in group.items():
            assert sha(ROOT/name) == value, name
    source = saved('reports_v3/asr_v44/source_verification.json')
    assert source['status'] == 'PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY'
    assert source['source_review_sha256'] == sha(PUB/'source_review.json')
    assert (source['primary_documents'],source['primary_pages'],source['supplementary_documents'],
            source['supplementary_pages_reextracted'],source['supplementary_pages_visually_reviewed']) == (29,86,8,638,26)
    assert source['unknown_fields_preserved'] == current['unknown_source_fields'] == 94
    assert source['usable_primary_date_sets'] == current['primary_dates_added'] == s['primary_record_dates_added'] == 26
    assert source['excluded_conflicted_event_indices'] == [26,27]
    assert [e['index'] for e in source['settlement_candidates']] == [0,1,2,3,17,19]
    assert (s['pure_cash_adapter_events'],s['mixed_adapter_events']) == (77,5)
    tests = saved('reports_v3/asr_v44/test_results.json')
    assert tests['status'] == 'PASS' and tests['tests'] == current['tests'] == 142
    assert tests['output_sha256'] == sha(PUB/'required_tests.txt')
    for name in ['old_executor_parity','execution_causality']:
        check = saved('reports_v3/asr_v44/'+name+'.json')
        assert check['status'] == 'PASS' and len(check['accounts']) == 12
    assert check['cutoff'] == plan['future_perturbation_cutoff'] == current['future_perturbation_cutoff'] == '2013-06-21'
    days = dict(asr=89,ridge=87,tsp_reversal_adapted=99,tsp_volume_adapted=92)
    assert current['known_days_per_strategy'] == days and len(s['accounts']) == 12
    assert all(a['known_calendar_rows'] == days[a['strategy']] for a in s['accounts'])
    assert audit['totals'] == dict(known_days=1101,fills=5804,candidates=126639,claims=25,
        paid_claims=25,mixed_credits=12,tax_disposals=21,tax_debits=21,tax_paid_cny='685.20')
    for field,total in [('known_account_days','known_days'),('fills','fills'),('historical_claims','claims'),
            ('historical_paid_claims','paid_claims'),('historical_share_credits','mixed_credits'),
            ('historical_tax_disposals','tax_disposals'),('historical_simulated_tax_debits','tax_debits'),
            ('historical_simulated_tax_debited_cny','tax_paid_cny')]:
        assert current[field] == audit['totals'][total]
    assert current['full_calendar_rows'] == audit['full_calendar_rows'] == 40200
    assert current['full_candidates'] == 126639
    assert audit['old_outputs_unchanged'] == 83 and audit['historical_weights_unchanged'] == 56
    assert audit['bundle_unchanged'] and not audit['actual_broker_tax_debit_verified']
    exposures = pd.read_csv(PUB/'reviewed_event_exposures.csv',dtype=str).fillna('')
    assert len(exposures) == 336
    assert exposures.claim_state.value_counts().to_dict() == dict(NO_ENTITLEMENT_ZERO_RECORD_HOLDING=168,
        ACCOUNT_UNRESOLVED=162,SUPPORTED_DIAGNOSTIC_CLAIM=6)
    assert exposures.loc[exposures.claim_state.eq('ACCOUNT_UNRESOLVED'),'physical_qty'].eq('').all()
    life = pd.read_csv(PUB/'historical_claim_lifecycle.csv',dtype=str).fillna('')
    prior = pd.read_csv(ROOT/'reports_v3/asr_v43/historical_claim_lifecycle.csv',dtype=str).fillna('')
    added = life[life.event_id.str.startswith('v44_')]
    pd.testing.assert_frame_equal(life[~life.index.isin(added.index)].reset_index(drop=True),prior,check_exact=True)
    assert len(life) == 25 and len(added) == 6 and life.cash_paid.eq('True').all()
    assert added.recorded_bonus_qty.eq('0').all() and added.original_entitlement_qty_remaining.eq('0').all()
    assert set(added.symbol) == {'sz002570','sz002431'}
    for a in s['accounts']:
        name = a['account']+'__ledger.json'
        before = saved('data_research/asr_v43/'+name); after = saved('data_research/asr_v44/'+name)
        for field in ['journal','tax_disposals']:
            assert after[field][:len(before[field])] == before[field], (name,field)
    transitions = saved('reports_v3/asr_v44/claim_transitions.json')
    assert transitions['status'] == 'PASS' and transitions['prior_claims'] == 19 and not transitions['transitions']
    asr = life[life.account.str.startswith('asr')]
    assert len(asr) == current['asr_tax_claims_still_unresolved'] == 4 and asr.net_pnl_cny.eq('').all()
    netting = saved('reports_v3/asr_v44/retained_asr_netting_path.json')
    assert netting['status'] == 'PASS' and netting['previous_claim_identities_preserved'] == 19
    assert [a['pending_tax_reserve_cny'] for a in netting['accounts']] == ['7.00','4.00','4.00']
    assert all(a['current_as_of'] == '2013-05-22' and a['net_pnl_cny'] is None for a in netting['accounts'])
    spec, batch = saved('research/asr_v45_primary_batch.json'), saved('reports_v3/asr_v44/batch_selection_verification.json')
    expected = {(a['first_interruption']['symbol'],a['first_interruption']['ex_date']) for a in s['accounts']}
    assert {(e['symbol'],e['ex_date']) for e in spec['events'] if e['discovery_role']=='FIRST_INTERRUPTION'} == expected
    assert len(spec['events']) == current['next_event_count'] == 28
    assert batch['status'] == 'PASS' and batch['eligible_extra_events'] == 181
    assert batch['registration_sha256'] == sha(ROOT/'research/asr_v45_primary_batch.json')
    for name,value in spec['input_sha256'].items():
        assert sha(ROOT/name) == value, name
    links = 0
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md','README.md',REPORT]:
        content = (ROOT/name).read_text()
        part = content if name == REPORT else content.split('## ')[0 if name=='README.md' else 1]
        assert 'v44' in part and 'PAPER_ONLY_BLOCKED' in part
        for target in re.findall(r'\]\(([^)]+)\)',part):
            if '://' not in target and not target.startswith('#'):
                assert ((ROOT/name).parent/target.split('#')[0]).exists(), (name,target)
                links += 1
    result = dict(status='PASS',frozen_results_commit=frozen,frozen_file_sha256=hashes,
        tests=142,independent_verification='PASS',execution_causality_accounts=12,
        known_account_days=1101,fills=5804,historical_claims=25,new_zero_bonus_transfer_claims=6,
        prior19_claim_identities_preserved=True,prior_journal_prefixes_preserved=True,
        publication_local_links_checked=links,prior_validation_fields_preserved=True,
        actual_broker_tax_debit_verified=False,new_pnl_in_release_check=False,qualified_win_rate=None)
    with (PUB/'release_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2); f.write('\n')
    print('PASS: frozen v44 publication,6 transfer claims,all prior paths and v45 scope agree')


if __name__ == '__main__':
    run(sys.argv[1])
