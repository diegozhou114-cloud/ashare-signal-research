"""Check the committed v38 publication and preserved historical evidence."""
import hashlib
import json
from pathlib import Path
import subprocess

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
BASE = 'aef20ba87df80f79f699c67aa6224e23f0ed3029'
FROZEN = 'd256e8d'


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
    assert new['prior_latest_research_before_v38'] == old['latest_research']
    assert new['latest_research'] == 'asr_v38_source_only_common_replay'
    current = new[new['latest_research']]
    assert current['status']=='PAPER_ONLY_BLOCKED' and current['qualified_win_rate'] is None
    assert not current['full_common_replay_complete'] and not current['live_trading_approved']
    pub = ROOT/'reports_v3/asr_v38'
    tests = saved('reports_v3/asr_v38/test_results.json')
    assert tests['status']=='PASS' and tests['tests']==97
    assert tests['output_sha256']==sha(pub/'required_tests.txt')
    audit = saved('reports_v3/asr_v38/verification.json')
    assert audit['status']=='PASS' and audit['totals']['known_days']==870 and audit['totals']['fills']==4304
    assert audit['historical_claims']==9 and audit['historical_paid_claims']==6
    assert audit['historical_tax_disposals']==audit['totals']['tax_debits']==3
    assert audit['totals']['tax_paid_cny']=='126.00' and audit['historical_simulated_tax_debit_verified']
    assert not audit['actual_broker_tax_debit_verified'] and not audit['mixed_new_share_tax_age_verified']
    assert audit['old_outputs_unchanged']==83 and audit['historical_weights_unchanged']==56
    assert audit['source_pdf_pages_reextracted']==21 and audit['exact_quotes']==41
    s = saved('reports_v3/asr_v38/summary.json')
    assert s['unchanged_executor'] and s['pure_cash_adapter_events']==74 and s['mixed_adapter_events']==2
    for group in ['implementation_sha256','output_sha256']:
        for p,h in s[group].items():
            assert sha(ROOT/p)==h
    causal = saved('reports_v3/asr_v38/execution_causality.json')
    assert causal['status']=='PASS' and len(causal['accounts'])==12 and causal['cutoff']=='2013-04-18'
    life = pd.read_csv(pub/'historical_claim_lifecycle.csv',dtype=str).fillna('')
    closed = life[life.symbol.eq('sz002361')]
    assert len(closed)==3 and closed.physical_exit_date.eq('2013-04-17').all()
    assert closed.recorded_bonus_qty.eq('140').all() and closed.recorded_transfer_qty.eq('560').all()
    assert closed.tax_debited_cny.eq('42.00').all() and closed.original_entitlement_qty_remaining.eq('0').all()
    assert closed.net_pnl_cny.tolist()==['-1083.59','-1091.99','-1108.80']
    unpaid = life[life.symbol.eq('sh600157')]
    assert len(unpaid)==3 and unpaid.cash_paid.eq('False').all() and unpaid.physical_exit_date.eq('').all()
    queue = saved('reports_v3/asr_v38/next_event_queue.json')
    registration = saved('research/asr_v39_first_interruptions.json')
    wanted = {('sz002151','2013-04-18'),('sh600521','2013-04-17'),('sz000901','2013-05-24')}
    assert {(e['symbol'],e['ex_date']) for e in queue['events']}==wanted
    assert {(e['symbol'],e['ex_date']) for e in registration['events']}==wanted
    assert sum(len(e['accounts']) for e in registration['events'])==12
    for p,h in registration['input_sha256'].items():
        assert sha(ROOT/p)==h
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        first = (ROOT/name).read_text().split('## ')[1]
        assert 'v38' in first and 'PAPER_ONLY_BLOCKED' in first and '3b4cfce' in first
    result = dict(status='PASS',frozen_results_commit=FROZEN,frozen_file_sha256=hashes,
        synchronized_state_files=4,prior_validation_fields_preserved=True,tests=97,
        independent_verification='PASS',execution_causality_accounts=12,next_event_queue=3,
        historical_simulated_tax_debit_verified=True,actual_broker_tax_debit_verified=False,
        new_pnl_in_release_check=False,qualified_win_rate=None)
    with (pub/'release_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS: frozen v38 publication, historical disposal evidence and next registration agree')


if __name__ == '__main__':
    run()
