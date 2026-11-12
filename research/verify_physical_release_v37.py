"""Verify committed v37 outputs and publication; do not rerun or optimize PnL."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
FROZEN = 'ebf3b0fd28d69efdab67b8e95db56535ab17b3ff'
BASE = '8e04f699c262e7b033d7c1ef44e471fc9af60147'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run():
    names = subprocess.check_output(['git','diff','--name-only',BASE,FROZEN],cwd=ROOT,text=True).splitlines()
    hashes = {}
    for name in names:
        p = ROOT/name
        assert p.read_bytes() == subprocess.check_output(['git','show',FROZEN+':'+name],cwd=ROOT), name
        hashes[name] = sha(p)
    old = json.loads(subprocess.check_output(['git','show',BASE+':reports_v3/validation.json'],cwd=ROOT))
    new = json.loads((ROOT/'reports_v3/validation.json').read_text())
    for k,v in old.items():
        if k != 'latest_research':
            assert new[k] == v
    assert new['prior_latest_research_before_v37'] == old['latest_research']
    assert new['latest_research'] == 'asr_v37_bounded_mixed_common_replay'
    current = new[new['latest_research']]
    assert current['status']=='PAPER_ONLY_BLOCKED' and current['qualified_win_rate'] is None
    assert not current['full_common_replay_complete'] and not current['live_trading_approved']
    pub = ROOT/'reports_v3/asr_v37'
    tests = json.loads((pub/'test_results.json').read_text())
    assert tests['status']=='PASS' and tests['tests']==97
    assert tests['output_sha256']==sha(pub/'required_tests.txt')
    audit = json.loads((pub/'verification.json').read_text())
    assert audit['status']=='PASS' and audit['totals']['known_days']==843 and audit['totals']['fills']==4070
    assert audit['historical_claims']==6 and audit['historical_paid_claims']==3
    assert audit['historical_tax_disposals']==0 and not audit['historical_tax_debit_verified']
    assert audit['old_outputs_unchanged']==83 and audit['historical_weights_unchanged']==56
    causal = json.loads((pub/'execution_causality.json').read_text())
    assert causal['status']=='PASS' and len(causal['accounts'])==12 and causal['cutoff']=='2013-04-16'
    queue = json.loads((pub/'next_event_queue.json').read_text())
    assert {(e['symbol'],e['ex_date']) for e in queue['events']} == {
        ('sz002236','2013-04-16'),('sz002018','2013-04-16'),('sh600310','2013-05-20'),('sz002521','2013-04-17')}
    assert sum(len(e['accounts']) for e in queue['events'])==12
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        first = (ROOT/name).read_text().split('## ')[1]
        assert 'v37' in first and 'PAPER_ONLY_BLOCKED' in first and '8e4d6cc' in first
    result = dict(status='PASS',frozen_results_commit=FROZEN,frozen_file_sha256=hashes,
        synchronized_state_files=4,prior_validation_fields_preserved=True,tests=97,
        independent_verification='PASS',execution_causality_accounts=12,next_event_queue=4,
        historical_tax_debit_verified=False,new_pnl_in_release_check=False,qualified_win_rate=None)
    with (pub/'release_verification.json').open('x') as f:
        json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS: frozen v37 files, publication, account arithmetic and next-event registration agree')


if __name__ == '__main__':
    run()
