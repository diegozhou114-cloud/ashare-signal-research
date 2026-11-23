"""Check frozen v45 publication against source, plan and independent audits."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
BASE='9bb44a5'
PUB=ROOT/'reports_v3/asr_v45'
REPORT='docs/asr-v45-table-zero-common-replay-2026-11-12.md'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def git_bytes(commit,name):
    return subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)


def run(frozen):
    frozen=subprocess.check_output(['git','rev-parse',frozen],cwd=ROOT,text=True).strip()
    names=subprocess.check_output(['git','diff','--name-only',BASE,frozen],cwd=ROOT,text=True).splitlines()
    hashes={}
    for name in names:
        assert (ROOT/name).read_bytes()==git_bytes(frozen,name),name
        hashes[name]=sha(ROOT/name)
    old=json.loads(git_bytes(BASE,'reports_v3/validation.json'));v=saved('reports_v3/validation.json')
    for k,value in old.items():
        if k!='latest_research':assert v[k]==value,k
    assert v['prior_latest_research_before_v45']==old['latest_research']
    assert v['latest_research']=='asr_v45_table_zero_common_replay'
    c=v[v['latest_research']];s=saved('reports_v3/asr_v45/summary.json');audit=saved('reports_v3/asr_v45/verification.json')
    assert c['status']==s['status']=='PAPER_ONLY_BLOCKED' and audit['status']=='PASS'
    for k in ['qualified_win_rate','whole_history_net_metrics']:assert c[k] is s[k] is None
    for k in ['model_retrained','parameter_search','strict_pit_qualified','live_trading_approved']:assert c[k] is s[k] is False
    assert not c['full_common_replay_complete'] and s['v37_policy_preserved']
    for commit,name in [('e8d2b07','research/asr_v45_primary_batch.json'),
                        ('ceaf476','research/asr_v45_domain_extension.json'),
                        ('ceaf476','reports_v3/asr_v45/source_review.json'),
                        ('ceaf476','reports_v3/asr_v45/supplement/source_review.json'),
                        (BASE,'research/asr_v45_replay_plan.json'),(BASE,'physical_replay_v45.py'),
                        (BASE,'transfer_settlement_v45.py'),(BASE,'run_asr_physical_v45.py')]:
        assert git_bytes(commit,name)==(ROOT/name).read_bytes(),name
        subprocess.run(['git','merge-base','--is-ancestor',commit,frozen],cwd=ROOT,check=True)
    assert c['registration_commit']==s['registration_commit']=='e8d2b07'
    assert c['source_review_and_domain_commit']==s['source_review_commit']=='ceaf476'
    assert c['implementation_commit']==c['replay_plan_commit']==BASE and s['replay_plan_commit'].startswith(BASE)
    plan=saved('research/asr_v45_replay_plan.json')
    for group in [s['implementation_sha256'],s['output_sha256'],plan['input_sha256']]:
        for name,h in group.items():assert sha(ROOT/name)==h,name
    source=saved('reports_v3/asr_v45/source_verification.json')
    assert source['status']=='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY'
    assert source['source_review_sha256']==sha(PUB/'source_review.json')
    assert (source['primary_documents'],source['primary_pages'],source['supplementary_documents'],
            source['supplementary_pages_reextracted'],source['supplementary_pages_visually_reviewed'])==(33,86,8,625,26)
    assert source['unknown_fields_preserved']==c['unknown_source_fields']==105
    assert source['usable_primary_date_sets']==c['primary_dates_added']==s['primary_record_dates_added']==26
    assert source['excluded_conflicted_event_indices']==[3,4]
    assert [e['index'] for e in source['settlement_candidates']]==[0,20,21,23]
    assert (s['pure_cash_adapter_events'],s['mixed_adapter_events'])==(79,7)
    tests=saved('reports_v3/asr_v45/test_results.json')
    assert tests['status']=='PASS' and tests['tests']==c['tests']==146
    assert tests['output_sha256']==sha(PUB/'required_tests.txt')
    for name in ['old_executor_parity','execution_causality']:
        check=saved('reports_v3/asr_v45/'+name+'.json')
        assert check['status']=='PASS' and len(check['accounts'])==12
    assert check['cutoff']==plan['future_perturbation_cutoff']==c['future_perturbation_cutoff']=='2013-06-21'
    days=dict(asr=91,ridge=87,tsp_reversal_adapted=100,tsp_volume_adapted=92)
    assert c['known_days_per_strategy']==days and len(s['accounts'])==12
    assert all(a['known_calendar_rows']==days[a['strategy']] for a in s['accounts'])
    assert audit['totals']==dict(known_days=1110,fills=5920,candidates=126639,claims=28,paid_claims=25,
        mixed_credits=12,tax_disposals=21,tax_debits=21,tax_paid_cny='685.20')
    for field,total in [('known_account_days','known_days'),('fills','fills'),('historical_claims','claims'),
            ('historical_paid_claims','paid_claims'),('historical_share_credits','mixed_credits'),
            ('historical_tax_disposals','tax_disposals'),('historical_simulated_tax_debits','tax_debits'),
            ('historical_simulated_tax_debited_cny','tax_paid_cny')]:assert c[field]==audit['totals'][total]
    assert c['full_calendar_rows']==audit['full_calendar_rows']==40200 and c['full_candidates']==126639
    assert audit['old_outputs_unchanged']==83 and audit['historical_weights_unchanged']==56 and audit['bundle_unchanged']
    assert not audit['actual_broker_tax_debit_verified']
    exp=pd.read_csv(PUB/'reviewed_event_exposures.csv',dtype=str).fillna('')
    assert len(exp)==336 and exp.claim_state.value_counts().to_dict()==dict(ACCOUNT_UNRESOLVED=246,
        NO_ENTITLEMENT_ZERO_RECORD_HOLDING=87,SUPPORTED_DIAGNOSTIC_CLAIM=3)
    assert exp.loc[exp.claim_state.eq('ACCOUNT_UNRESOLVED'),'physical_qty'].eq('').all()
    life=pd.read_csv(PUB/'historical_claim_lifecycle.csv',dtype=str).fillna('')
    prior=pd.read_csv(ROOT/'reports_v3/asr_v44/historical_claim_lifecycle.csv',dtype=str).fillna('')
    added=life[life.event_id.str.startswith('v45_')]
    pd.testing.assert_frame_equal(life[~life.index.isin(added.index)].reset_index(drop=True),prior,check_exact=True)
    assert len(life)==28 and len(added)==3 and set(added.symbol)=={'sh600389'}
    assert added.cash_paid.eq('False').all() and added.cash_initial_net_cny.eq('60.80').all()
    assert added.original_entitlement_qty_remaining.eq('400').all() and added.net_pnl_cny.eq('').all()
    assert added.recorded_bonus_qty.eq('0').all() and added.recorded_transfer_qty.eq('0').all()
    assert not added.tax_debited_cny.map(float).any()
    for a in s['accounts']:
        name=a['account']+'__ledger.json';before=saved('data_research/asr_v44/'+name);after=saved('data_research/asr_v45/'+name)
        for key in ['journal','tax_disposals']:assert after[key][:len(before[key])]==before[key],(name,key)
    trans=saved('reports_v3/asr_v45/claim_transitions.json')
    assert trans['status']=='PASS' and trans['prior_claims']==25 and not trans['transitions']
    asr=life[life.account.str.startswith('asr')]
    assert len(asr)==c['asr_tax_claims_still_unresolved']==7 and asr.net_pnl_cny.eq('').all()
    assert len(asr[asr.symbol.eq('sz000799')])==c['prior_asr_tax_claims_still_unresolved']==4
    net=saved('reports_v3/asr_v45/retained_asr_netting_path.json')
    assert net['status']=='PASS' and net['previous_claim_identities_preserved']==25
    assert [a['pending_tax_reserve_cny'] for a in net['accounts']]==c['pending_asr_account_reserve_cny']==['16.60','13.60','13.60']
    assert [a['original_entitlement_qty_remaining'] for a in net['accounts']]==[500,400,400]
    assert all(a['current_as_of']=='2013-05-24' and a['net_pnl_cny'] is None for a in net['accounts'])
    spec=saved('research/asr_v46_primary_batch.json');batch=saved('reports_v3/asr_v45/batch_selection_verification.json')
    expected={(a['first_interruption']['symbol'],a['first_interruption']['ex_date']) for a in s['accounts']}
    assert {(e['symbol'],e['ex_date']) for e in spec['events'] if e['discovery_role']=='FIRST_INTERRUPTION'}==expected
    assert len(spec['events'])==c['next_event_count']==28 and batch['status']=='PASS' and batch['eligible_extra_events']==157
    assert batch['registration_sha256']==sha(ROOT/'research/asr_v46_primary_batch.json')
    for name,h in spec['input_sha256'].items():assert sha(ROOT/name)==h,name
    links=0
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md','README.md',REPORT]:
        content=(ROOT/name).read_text();part=content if name==REPORT else content.split('## ')[0 if name=='README.md' else 1]
        assert 'v45' in part and 'PAPER_ONLY_BLOCKED' in part
        for target in re.findall(r'\]\(([^)]+)\)',part):
            if '://' not in target and not target.startswith('#'):
                assert ((ROOT/name).parent/target.split('#')[0]).exists(),(name,target)
                links+=1
    output=dict(status='PASS',frozen_results_commit=frozen,frozen_file_sha256=hashes,tests=146,
        independent_verification='PASS',execution_causality_accounts=12,known_account_days=1110,fills=5920,
        historical_claims=28,new_cash_unpaid_claims=3,new_historical_table_share_credits=0,
        prior25_claim_identities_preserved=True,prior_journal_prefixes_preserved=True,publication_local_links_checked=links,
        prior_validation_fields_preserved=True,actual_broker_tax_debit_verified=False,new_pnl_in_release_check=False,qualified_win_rate=None)
    with (PUB/'release_verification.json').open('x') as f:json.dump(output,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS: frozen v45 publication,3 unpaid Jiangshan claims,all old paths and v46 scope agree')


if __name__=='__main__':run(sys.argv[1])
