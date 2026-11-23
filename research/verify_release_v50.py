"""Check committed publication against frozen sources,account groups and audit evidence."""
import hashlib
from decimal import Decimal
import json
from pathlib import Path
import re
import subprocess
import sys
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v50'
REPORT='docs/asr-v50-guyuelongshan-primary-date-common-replay-2026-11-13.md'


def saved(path):return json.loads((ROOT/path).read_text())


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def run(commit):
    names=[REPORT,'README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md',
        'reports_v3/validation.json','research/asr_v51_next_step_protocol.json',
        'reports_v3/asr_v50/publication_contract.json','research/verify_release_v50.py']
    for name in names:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT)
    contract=saved('reports_v3/asr_v50/publication_contract.json')
    for name,digest in contract['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    summary=saved('reports_v3/asr_v50/summary.json')
    audit=saved('reports_v3/asr_v50/verification.json')
    changes=saved('reports_v3/asr_v50/account_changes.json')
    assert contract['status']==summary['status']=='PAPER_ONLY_BLOCKED'
    assert contract['groups']==audit['groups']==changes['groups']
    for name in ['verification','account_changes','old_executor_parity','execution_causality','test_results']:
        assert saved(f'reports_v3/asr_v50/{name}.json')['status']=='PASS'
    source=saved('reports_v3/asr_v50/source_verification.json')
    assert source['status']=='PASS_SOURCE_PROVENANCE_AND_SCOPED_TERMS_ONLY'
    assert (source['unique_documents'],source['unique_pages'],source['exact_citations'])==(7,109,142)
    assert source['agm_literal_date_conflict_preserved'] and source['supplement_amounts_arithmetic_only']
    assert source['rejected_html_responses']==6 and not source['actual_broker_payment_proven']
    assert len(source['date_overlays'])==summary['primary_dates_added']==1
    assert not source['settlement_candidates'] and summary['new_settlement_events']==0
    assert summary['pure_cash_adapter_events']==80 and summary['mixed_adapter_events']==9
    for key in ['qualified_win_rate','whole_history_net_metrics','probabilities','weighted_result','global_return_bounds']:
        assert summary[key] is None
    for key in ['actual_allocation_verified','actual_broker_reconciled','strict_pit_qualified','model_retrained','parameter_search','new_final_holdout','live_trading_approved','old_outputs_modified']:
        assert summary[key] is False
    assert summary['full_old_18_account_parity'] and summary['all_six_alternatives_retained']
    for group in ['output_sha256','implementation_sha256']:
        for name,digest in summary[group].items():assert sha(ROOT/name)==digest,name
    tests=saved('reports_v3/asr_v50/test_results.json')
    assert tests['tests']==contract['tests']==162 and tests['output_sha256']==sha(PUB/'test_log.txt')
    causal=saved('reports_v3/asr_v50/execution_causality.json')
    assert causal['cutoff']=='2013-06-21' and len(causal['accounts'])==18
    assert len(saved('reports_v3/asr_v50/old_executor_parity.json')['accounts'])==18
    assert audit['groups']['deterministic']['known_days']==1122 and audit['groups']['conditional']['known_days']==558
    assert audit['old_outputs_unchanged']==83 and audit['historical_weights_unchanged']==56 and audit['bundle_unchanged']
    assert not changes['new_claim_rows'] and not changes['prior_claim_state_transitions']
    assert changes['prior_claim_copies_preserved']==54
    byname={a['account']:a for a in summary['accounts']}
    for path in changes['accounts']:
        name=path['account'];account=byname[name]
        assert path['first_interruption']==account['first_interruption']
        version=49
        old=saved(f'data_research/asr_v{version}/{name}__ledger.json')
        now=saved(f'data_research/asr_v50/{name}__ledger.json')
        expected=next(r for r in contract['account_progress'] if r['account']==name)
        for key in ['known_days_before','known_days_after','added_known_days','last_complete_date','first_interruption']:
            assert path[key]==expected[key],(name,key)
        assert path['added_known_days']==0 and path['ledger_exactly_unchanged'] and old==now
        if name.startswith('tsp_reversal_adapted'):
            assert path['known_days_after']==104 and path['last_complete_date']=='2013-06-17'
            assert path['first_interruption']['symbol']=='sh600277' and path['first_interruption']['date']=='2013-06-18'
    claims=pd.read_csv(PUB/'claim_lifecycle.csv',dtype=str).fillna('')
    for name,stats in audit['groups'].items():
        group=claims[claims.group.eq(name)]
        assert len(group)==stats['claims'] and int(group.paid.eq('True').sum())==stats['paid_claims']
    exposure=pd.read_csv(PUB/'reviewed_event_exposures.csv',dtype=str).fillna('')
    zero=exposure[exposure.state.eq('NO_ENTITLEMENT_ZERO_RECORD_HOLDING')]
    assert len(zero)==contract['zero_record_holdings'] and zero.symbol.eq('sh600059').all()
    assert all(Decimal(value)==0 for value in zero.physical_qty)
    next_step=saved('research/asr_v51_next_step_protocol.json')
    assert next_step['new_priority_source_tasks']==contract['next_source_tasks']
    assert not any(next_step[k] for k in ['source_collected','source_reviewed','new_event_adapted','new_replay_run','model_retrained'])
    for name,digest in next_step['input_sha256'].items():assert sha(ROOT/name)==digest,name
    baseline='82d07fa'
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',baseline+':'+name],cwd=ROOT).decode()
        assert (ROOT/name).read_text().endswith(before.split('\n\n',1)[1]),name
    before_readme=subprocess.check_output(['git','show',baseline+':README.md'],cwd=ROOT).decode()
    assert (ROOT/'README.md').read_text().endswith(before_readme[before_readme.index('## 历史v10'):])
    before=saved('reports_v3/validation.json')
    previous=json.loads(subprocess.check_output(['git','show',baseline+':reports_v3/validation.json'],cwd=ROOT))
    assert all(before[k]==v for k,v in previous.items() if k!='latest_research')
    assert before['prior_latest_research_before_v50']==previous['latest_research']
    assert before['latest_research']=='asr_v50_primary_date_common_replay'
    links=0
    for name in names[:5]:
        raw=(ROOT/name).read_text()
        current=raw if name==REPORT else raw[:raw.index('## 历史v10')] if name=='README.md' else raw.split('## ')[1]
        assert 'v50' in current and 'PAPER_ONLY_BLOCKED' in current
        for target in re.findall(r'\]\(([^)]+)\)',current):
            if '://' not in target and not target.startswith('#'):
                assert ((ROOT/name).parent/target.split('#')[0]).exists(),(name,target)
                links+=1
    for revision in ['0c1b69a','5ae409c','287ec61','e701683',contract['results_commit']]:
        subprocess.run(['git','merge-base','--is-ancestor',revision,commit],cwd=ROOT,check=True)
    result=dict(status='PASS',publication_commit=commit,frozen_file_sha256={n:sha(ROOT/n) for n in names},
        tests=162,deterministic_accounts=12,conditional_accounts=6,groups=audit['groups'],
        source_unique_pages=109,source_exact_citations=142,local_links_checked=links,
        all_registered_paths_preserved=True,next_source_collected=False,external_review=False,qualified_win_rate=None)
    with (PUB/'release_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS v50 publication: scoped source facts,all18 paths,grouped audits and v51 registration agree')


if __name__=='__main__':run(sys.argv[1])
