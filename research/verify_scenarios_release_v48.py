"""Check the committed publication against all audited conditional paths."""
from decimal import Decimal as D
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
PUB = ROOT/'reports_v3/asr_v48'
REPORT = 'docs/asr-v48-conditional-allocation-2026-11-13.md'


def saved(path):
    return json.loads((ROOT/path).read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(commit):
    contract = saved('reports_v3/asr_v48/publication_contract.json')
    names = [REPORT,'MODEL_STATUS.md','README.md','CHANGELOG.md','reports_v3/fix_log.md',
             'reports_v3/validation.json','research/asr_v49_next_step_protocol.json',
             'reports_v3/asr_v48/publication_contract.json','research/verify_scenarios_release_v48.py']
    for name in names:
        assert (ROOT/name).read_bytes() == subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
    for path,digest in contract['frozen_sha256'].items():
        assert sha(ROOT/path) == digest,path
    s = saved('reports_v3/asr_v48/summary.json')
    audit = saved('reports_v3/asr_v48/verification.json')
    paths = saved('reports_v3/asr_v48/conditional_paths.json')
    assert contract['status'] == s['status'] == 'PAPER_ONLY_BLOCKED'
    assert audit['status'] == paths['status'] == 'PASS'
    assert audit['totals'] == contract['totals']
    for key in ['qualified_win_rate','whole_history_net_metrics','probabilities','weighted_result','global_return_bounds']:
        assert s[key] is None
    for key in ['original_deterministic_modified','actual_allocation_verified','actual_broker_reconciled',
                'strict_pit_qualified','model_retrained','parameter_search','live_trading_approved']:
        assert s[key] is False
    assert s['new_source_requests'] == 0 and s['full_old_12_account_parity']
    for group in ['output_sha256','implementation_sha256']:
        for name,digest in s[group].items():assert sha(ROOT/name) == digest,name
    original = saved('research/asr_v48_next_step_protocol.json')
    expected = {(a['account'],q) for a in original['scope']['accounts'] for q in a['conservative_integer_alternatives']}
    assert {(a['base_account'],a['allocation_case']['transfer_qty']) for a in s['accounts']} == expected
    assert len(s['accounts']) == len(paths['accounts']) == len(expected) == 6
    tests = saved('reports_v3/asr_v48/test_results.json')
    assert tests['status'] == 'PASS' and tests['tests'] == contract['tests'] == 162
    assert tests['output_sha256'] == sha(PUB/'test_log.txt')
    for name,count in [('old_executor_parity',12),('execution_causality',6)]:
        check = saved(f'reports_v3/asr_v48/{name}.json')
        assert check['status']=='PASS' and len(check['accounts'])==count
    assert check['cutoff'] == '2013-06-21'
    amendment = saved('research/asr_v48_audit_amendment.json')
    assert sha(ROOT/'research/verify_scenarios_v48.py') == amendment['corrected_auditor_sha256']
    for group in ['initial_failure_sha256','unchanged_output_sha256']:
        for name,digest in amendment[group].items():assert sha(ROOT/name)==digest,name
    for revision in ['196ef70','1ac7d0b','8bcd357']:
        subprocess.run(['git','merge-base','--is-ancestor',revision,commit],cwd=ROOT,check=True)
    report = (ROOT/REPORT).read_text()
    for a,path in zip(s['accounts'],paths['accounts']):
        assert a['account']==path['account']
        frame = pd.read_csv(ROOT/f"data_research/asr_v48/{a['account']}__equity.csv",dtype=str).fillna('')
        last = frame[frame.state.eq('KNOWN_DIAGNOSTIC')].iloc[-1]
        assert path['last_complete_date'] == last.date == '2013-05-28'
        assert a['known_calendar_rows'] == path['known_days'] == 93
        assert a['first_interruption']==path['first_interruption']
        assert path['first_interruption']['symbol']=='sz002028' and path['first_interruption']['date']=='2013-05-29'
        assert path['first_interruption']['clock']=='PRE_OPEN'
        assert path['target_cash_paid'] and not path['target_sold_after_record']
        assert path['target_tax_debited_cny']=='0' and path['target_final_net_pnl_cny'] is None
        row = f"| {a['slippage_bps']}bp | {a['allocation_case']['transfer_qty']} | {D(last.cash):,.2f} | {D(last.nav_cny):,.2f} | {D(last.dividend_tax_reserve):.2f} | {path['target_physical_shares']:,} |"
        assert row in report,row
    claims = pd.read_csv(PUB/'conditional_claim_lifecycle.csv',dtype=str).fillna('')
    assert len(claims)==audit['totals']['claims']==paths['claim_rows']==26
    assert int(claims.cash_paid.eq('True').sum())==audit['totals']['paid_claims']==20
    assert paths['prior_claim_copies_preserved']==14 and paths['new_conditional_claim_rows']==12
    assert len(paths['prior_claim_transitions'])==6
    next_step = saved('research/asr_v49_next_step_protocol.json')
    assert [t['symbol'] for t in next_step['priority_source_tasks']]==['sz002028','sz002500']
    assert not any(next_step[k] for k in ['source_collected','source_reviewed','new_event_adapted','new_replay_run','model_retrained'])
    for name,digest in next_step['input_sha256'].items():assert sha(ROOT/name)==digest,name
    master = pd.read_csv(ROOT/'data_research/asr_v6/qualified/security_master.csv',dtype=str).fillna('')
    assert master.loc[master.symbol.eq('sz002500'),'provider_name'].tolist()==['山西证券']
    assert next_step['priority_source_tasks'][1]['historical_name_verified'] is False
    # Historical status bodies and every existing validation section are retained.
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before = subprocess.check_output(['git','show','8bcd357:'+name],cwd=ROOT).decode()
        assert (ROOT/name).read_text().endswith(before.split('\n\n',1)[1]),name
    old_validation = json.loads(subprocess.check_output(['git','show','8bcd357:reports_v3/validation.json'],cwd=ROOT))
    current = saved('reports_v3/validation.json')
    assert all(current[k]==v for k,v in old_validation.items() if k!='latest_research')
    assert current['prior_latest_research_before_v48']==old_validation['latest_research']
    assert current['latest_research']=='asr_v48_conditional_allocation'
    links=0
    for name in names[:5]:
        text=(ROOT/name).read_text()
        current=text if name==REPORT else text.split('## ')[0 if name=='README.md' else 1]
        assert 'v48' in current and 'PAPER_ONLY_BLOCKED' in current
        for target in re.findall(r'\]\(([^)]+)\)',current):
            if '://' not in target and not target.startswith('#'):
                assert ((ROOT/name).parent/target.split('#')[0]).exists(),(name,target)
                links+=1
    result=dict(status='PASS',frozen_results_commit=commit,
        frozen_file_sha256={n:sha(ROOT/n) for n in names},tests=162,scenario_accounts=6,
        known_conditional_account_days=audit['totals']['known_days'],fills=audit['totals']['fills'],
        original_deterministic_modified=False,auditor_initial_failure_retained=True,
        all_registered_alternatives_preserved=True,publication_local_links_checked=links,
        next_source_collected=False,actual_allocation_verified=False,qualified_win_rate=None)
    with (PUB/'release_verification.json').open('x') as handle:
        json.dump(result,handle,ensure_ascii=False,indent=2);handle.write('\n')
    print('PASS frozen v48 publication: all six conditional paths, audits, failure record and v49 scope agree')


if __name__ == '__main__':
    run(sys.argv[1])
