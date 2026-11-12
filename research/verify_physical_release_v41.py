"""Check the committed v41 publication and preserved historical evidence."""
import hashlib
from decimal import Decimal
import json
from pathlib import Path
import subprocess

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASE = '9907ca7ca23b7b1bd95dd0790aa8cd1af7495be2'
FROZEN = 'd3b539a'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def saved(name):
    return json.loads((ROOT/name).read_text())


def run():
    names = subprocess.check_output(['git','diff','--name-only',BASE,FROZEN],cwd=ROOT,text=True).splitlines()
    hashes = {}
    for name in names:
        path = ROOT/name
        assert path.read_bytes() == subprocess.check_output(['git','show',FROZEN+':'+name],cwd=ROOT), name
        hashes[name] = sha(path)
    old = json.loads(subprocess.check_output(['git','show',BASE+':reports_v3/validation.json'],cwd=ROOT))
    new = saved('reports_v3/validation.json')
    for k,v in old.items():
        if k != 'latest_research':
            assert new[k] == v
    assert new['prior_latest_research_before_v41'] == old['latest_research']
    assert new['latest_research'] == 'asr_v41_net_tax_holdings_common_replay'
    current = new[new['latest_research']]
    assert current['status']=='PAPER_ONLY_BLOCKED' and current['qualified_win_rate'] is None
    assert not current['full_common_replay_complete'] and not current['live_trading_approved']
    pub = ROOT/'reports_v3/asr_v41'
    tests = saved('reports_v3/asr_v41/test_results.json')
    assert tests['status']=='PASS' and tests['tests']==97
    assert tests['output_sha256']==sha(pub/'required_tests.txt')
    audit = saved('reports_v3/asr_v41/verification.json')
    assert audit['status']=='PASS' and audit['totals']['known_days']==948 and audit['totals']['fills']==4676
    assert audit['historical_claims']==13 and audit['historical_paid_claims']==13
    assert audit['historical_tax_disposals']==audit['totals']['tax_debits']==9
    assert audit['totals']['tax_paid_cny']=='531.00' and audit['historical_simulated_tax_debit_verified']
    assert not audit['actual_broker_tax_debit_verified'] and not audit['mixed_new_share_tax_age_verified']
    assert audit['old_outputs_unchanged']==83 and audit['historical_weights_unchanged']==56
    assert audit['source_pdf_pages_reextracted']==8 and audit['exact_quotes']==27
    s = saved('reports_v3/asr_v41/summary.json')
    assert s['unchanged_executor'] and s['pure_cash_adapter_events']==74 and s['mixed_adapter_events']==2
    for group in ['implementation_sha256','output_sha256']:
        for p,h in s[group].items():
            assert sha(ROOT/p)==h
    causal = saved('reports_v3/asr_v41/execution_causality.json')
    assert causal['status']=='PASS' and len(causal['accounts'])==12 and causal['cutoff']=='2013-06-03'
    life = pd.read_csv(pub/'historical_claim_lifecycle.csv',dtype=str).fillna('')
    closed = life[life.symbol.eq('sz002361')]
    assert len(closed)==3 and closed.physical_exit_date.eq('2013-04-17').all()
    assert closed.recorded_bonus_qty.eq('140').all() and closed.recorded_transfer_qty.eq('560').all()
    assert closed.tax_debited_cny.eq('42.00').all() and closed.original_entitlement_qty_remaining.eq('0').all()
    assert closed.net_pnl_cny.tolist()==['-1083.59','-1091.99','-1108.80']
    cash = life[life.symbol.eq('sh600157')]
    assert len(cash)==3 and cash.cash_paid.eq('True').all()
    assert cash.physical_exit_date.eq('2013-04-17').all() and cash.cash_credit_dates.eq('2013-04-18').all()
    assert cash.cash_initial_net_cny.eq('313.50').all() and cash.tax_debited_cny.eq('49.50').all()
    assert cash.original_entitlement_qty_remaining.eq('0').all()
    mixed = life[life.symbol.eq('sz002018')]
    assert len(mixed)==3 and mixed.cash_paid.eq('True').all()
    assert mixed.recorded_bonus_qty.eq('450').all() and mixed.recorded_transfer_qty.eq('150').all()
    assert mixed.physical_exit_date.eq('2013-04-17').all() and mixed.tax_debited_cny.eq('85.50').all()
    assert mixed.original_entitlement_qty_remaining.eq('0').all()
    prior = life[life.symbol.ne('sz000799')].reset_index(drop=True)
    old_life = pd.read_csv(ROOT/'reports_v3/asr_v40/historical_claim_lifecycle.csv',dtype=str).fillna('')
    pd.testing.assert_frame_equal(prior[old_life.columns],old_life,check_exact=True)
    assert prior[old_life.columns].to_csv(index=False).encode() == (ROOT/'reports_v3/asr_v40/historical_claim_lifecycle.csv').read_bytes()
    new_claims = life[life.symbol.eq('sz000799')]
    assert len(new_claims)==4 and new_claims.cash_paid.eq('True').all()
    assert new_claims.original_entitlement_qty_remaining.map(int).sum()==1300
    assert new_claims.physical_exit_date.eq('2013-05-06').all() and new_claims.net_pnl_cny.eq('').all()
    path = saved('reports_v3/asr_v41/historical_netting_path.json')
    assert path['status']=='PASS' and len(path['accounts'])==3
    assert [r['initial_net_cash_cny'] for r in path['accounts']]==['95.00','76.00','76.00']
    assert [r['pending_tax_reserve_cny'] for r in path['accounts']]==['7.00','4.00','4.00']
    assert all(r['daily_net_tax_disposal_qty']==0 and r['net_pnl_cny'] is None for r in path['accounts'])
    exposures = pd.read_csv(pub/'reviewed_event_exposures.csv',dtype=str).fillna('')
    for event in saved('research/asr_v41_first_interruptions.json')['events']:
        rows = exposures[exposures.account.isin(event['accounts']) & exposures.symbol.eq(event['symbol']) & exposures.ex_date.eq(event['ex_date'])]
        assert len(rows)==len(event['accounts']) and rows.record_close_known.eq('True').all()
        assert rows.physical_qty.map(Decimal).eq(Decimal(0)).all()
        assert rows.claim_state.eq('NO_ENTITLEMENT_ZERO_RECORD_HOLDING').all()
    queue = saved('reports_v3/asr_v41/next_event_queue.json')
    registration = saved('research/asr_v42_primary_batch.json')
    wanted = {('sz002588','2013-05-08'),('sz002275','2013-04-24'),('sh600527','2013-06-04'),('sh600114','2013-04-23')}
    assert {(e['symbol'],e['ex_date']) for e in queue['events']}==wanted
    assert {(e['symbol'],e['ex_date']) for e in registration['events'] if e['discovery_role']=='FIRST_INTERRUPTION'}==wanted
    assert len(registration['events'])==28 and registration['lookahead']['selected_extra_events']==24
    batch = saved('reports_v3/asr_v41/batch_selection_verification.json')
    assert batch['status']=='PASS' and batch['eligible_extra_events']==137
    assert batch['registration_sha256']==sha(ROOT/'research/asr_v42_primary_batch.json')
    assert sum(len(e['accounts']) for e in registration['events'])==12
    for p,h in registration['input_sha256'].items():
        assert sha(ROOT/p)==h
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        first = (ROOT/name).read_text().split('## ')[1]
        assert 'v41' in first and 'PAPER_ONLY_BLOCKED' in first and '7b65ed8' in first
    result = dict(status='PASS',frozen_results_commit=FROZEN,frozen_file_sha256=hashes,
        synchronized_state_files=4,prior_validation_fields_preserved=True,tests=97,
        independent_verification='PASS',execution_causality_accounts=12,next_event_queue=4,registered_source_events=28,
        historical_simulated_tax_debit_verified=True,actual_broker_tax_debit_verified=False,
        new_pnl_in_release_check=False,qualified_win_rate=None)
    with (pub/'release_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS: frozen v41 publication, historical disposal evidence and next registration agree')


if __name__ == '__main__':
    run()
