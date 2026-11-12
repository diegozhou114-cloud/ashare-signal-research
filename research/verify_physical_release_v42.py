"""Check a committed v42 publication, provenance and preserved prior results."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASE = '5b39a2a0303fe6a4ad310aef1aa40c8e275fb681'
PUB = ROOT/'reports_v3/asr_v42'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def run(frozen):
    frozen = subprocess.check_output(['git','rev-parse',frozen],cwd=ROOT,text=True).strip()
    names = subprocess.check_output(['git','diff','--name-only',BASE,frozen],cwd=ROOT,text=True).splitlines()
    hashes = {}
    for name in names:
        p = ROOT/name
        assert p.read_bytes() == subprocess.check_output(['git','show',frozen+':'+name],cwd=ROOT), name
        hashes[name] = sha(p)
    old = json.loads(subprocess.check_output(['git','show',BASE+':reports_v3/validation.json'],cwd=ROOT))
    new = saved('reports_v3/validation.json')
    for k,v in old.items():
        if k != 'latest_research':
            assert new[k] == v, k
    assert new['prior_latest_research_before_v42'] == old['latest_research']
    assert new['latest_research'] == 'asr_v42_batch_dates_common_replay'
    current = new[new['latest_research']]
    assert current['status'] == 'PAPER_ONLY_BLOCKED' and current['qualified_win_rate'] is None
    assert not current['full_common_replay_complete'] and not current['live_trading_approved']
    s = saved('reports_v3/asr_v42/summary.json')
    for group in ['implementation_sha256','output_sha256']:
        for p,h in s[group].items():
            assert sha(ROOT/p) == h, p
    assert s['unchanged_executor'] and s['pure_cash_adapter_events'] == 74 and s['mixed_adapter_events'] == 2
    assert s['primary_record_dates_added'] == 28 and s['qualified_win_rate'] is s['whole_history_net_metrics'] is None
    assert len(s['accounts']) == 12 and all(a['qualified_win_rate'] is None for a in s['accounts'])
    tests = saved('reports_v3/asr_v42/test_results.json')
    assert tests['status'] == 'PASS' and tests['tests'] == current['tests'] == 97
    assert tests['output_sha256'] == sha(PUB/'required_tests.txt')
    audit = saved('reports_v3/asr_v42/verification.json')
    assert audit['status'] == 'PASS' and audit['totals'] == dict(known_days=1050,fills=5390,candidates=126639,
        claims=19,paid_claims=16,mixed_credits=6,tax_disposals=12,tax_debits=12,tax_paid_cny='570.00')
    assert current['known_account_days'] == audit['totals']['known_days']
    assert current['fills'] == audit['totals']['fills']
    assert audit['old_outputs_unchanged'] == 83 and audit['historical_weights_unchanged'] == 56
    assert audit['bundle_unchanged'] and not audit['actual_broker_tax_debit_verified']
    causal = saved('reports_v3/asr_v42/execution_causality.json')
    assert causal['status'] == 'PASS' and len(causal['accounts']) == 12 and causal['cutoff'] == '2013-06-14'
    source = saved('reports_v3/asr_v42/source_verification.json')
    assert source['status'] == 'PASS_SOURCE_PROVENANCE_ONLY'
    assert (source['documents'],source['pdf_pages_reextracted'],source['exact_term_quotes'],source['all_exact_quotes']) == (34,86,228,348)
    assert source['source_review_sha256'] == sha(PUB/'source_review.json') == s['source_review_sha256']
    assert source['visual_manifest_sha256'] == sha(PUB/'visual_manifest.json')
    exposures = pd.read_csv(PUB/'reviewed_event_exposures.csv',dtype=str).fillna('')
    assert len(exposures) == 336 and exposures.claim_state.value_counts().to_dict() == dict(NO_ENTITLEMENT_ZERO_RECORD_HOLDING=327,ACCOUNT_UNRESOLVED=9)
    assert exposures.loc[exposures.claim_state.eq('ACCOUNT_UNRESOLVED'),'physical_qty'].eq('').all()
    life = pd.read_csv(PUB/'historical_claim_lifecycle.csv',dtype=str).fillna('')
    prior = pd.read_csv(ROOT/'reports_v3/asr_v41/historical_claim_lifecycle.csv',dtype=str).fillna('')
    columns = ['account','event_id','tax_lot_id']
    keys = set(prior[columns].itertuples(index=False,name=None))
    retained = life[[x in keys for x in life[columns].itertuples(index=False,name=None)]].reset_index(drop=True)
    pd.testing.assert_frame_equal(retained[prior.columns],prior,check_exact=True)
    assert len(life) == 19 and life.cash_paid.eq('True').sum() == 16
    ridge = life[life.account.str.startswith('ridge') & life.symbol.eq('sz000799')]
    assert ridge.net_pnl_cny.tolist() == ['-1010.53','-818.66','-835.17']
    assert ridge.tax_debited_cny.tolist() == ['15.00','12.00','12.00']
    unpaid = life[life.symbol.eq('sz000852')]
    assert len(unpaid) == 3 and unpaid.cash_paid.eq('False').all()
    assert unpaid.cash_initial_net_cny.eq('114.00').all() and unpaid.cash_credit_dates.eq('').all() and unpaid.net_pnl_cny.eq('').all()
    asr = life[life.account.str.startswith('asr')]
    assert len(asr) == 4 and asr.net_pnl_cny.eq('').all() and asr.original_entitlement_qty_remaining.map(int).sum() == 1300
    path = saved('reports_v3/asr_v42/retained_asr_netting_path.json')
    assert path['status'] == 'PASS' and len(path['accounts']) == 3 and path['previous_claims_preserved'] == 13
    assert all(r['current_as_of'] == '2013-05-15' and r['net_pnl_cny'] is None for r in path['accounts'])
    next_spec = saved('research/asr_v43_primary_batch.json')
    expected = {(a['first_interruption']['symbol'],a['first_interruption']['ex_date']) for a in s['accounts']}
    assert {(e['symbol'],e['ex_date']) for e in next_spec['events'] if e['discovery_role'] == 'FIRST_INTERRUPTION'} == expected
    batch = saved('reports_v3/asr_v42/batch_selection_verification.json')
    assert batch['status'] == 'PASS' and batch['eligible_extra_events'] == 198 and batch['selected_extra_events'] == 24
    assert batch['registration_sha256'] == sha(ROOT/'research/asr_v43_primary_batch.json')
    for p,h in next_spec['input_sha256'].items():
        assert sha(ROOT/p) == h, p
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        first = (ROOT/name).read_text().split('## ')[1]
        assert 'v42' in first and 'PAPER_ONLY_BLOCKED' in first and 'b09d17b' in first and '1,050' in first
    assert 'asr v42' in (ROOT/'README.md').read_text().split('## ')[0]
    result = dict(status='PASS',frozen_results_commit=frozen,frozen_file_sha256=hashes,
        synchronized_state_files=4,readme_current=True,prior_validation_fields_preserved=True,
        tests=97,independent_verification='PASS',execution_causality_accounts=12,
        source_review_documents=34,source_review_pages=86,known_account_days=1050,fills=5390,
        historical_claims=19,historical_paid_claims=16,prior13_claim_rows_preserved=True,
        next_mandatory_events=4,next_registered_events=28,actual_broker_tax_debit_verified=False,
        new_pnl_in_release_check=False,qualified_win_rate=None)
    with (PUB/'release_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS: committed v42 publication,all prior claims and next28-event registration agree')


if __name__ == '__main__':
    run(sys.argv[1])
