"""Check a source-only release against committed provenance and unchanged replay."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PUB=ROOT/'reports_v3/asr_v51'
REPORT='docs/asr-v51-yili-primary-conflict-audit-2026-11-13.md'


def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def saved(path):return json.loads((ROOT/path).read_text())


def run(commit):
    contract=saved('reports_v3/asr_v51/publication_contract.json')
    for name in contract['publication_files']:
        assert (ROOT/name).read_bytes()==subprocess.check_output(['git','show',commit+':'+name],cwd=ROOT),name
    for name,digest in contract['frozen_sha256'].items():assert sha(ROOT/name)==digest,name
    summary=saved('reports_v3/asr_v51/summary.json')
    assert summary['status']=='PAPER_ONLY_BLOCKED' and not summary['new_market_replay']
    assert summary['last_verified_replay']=='asr_v50' and summary['last_verified_accounts']==18
    prior=saved('reports_v3/asr_v50/summary.json')
    groups=saved('reports_v3/asr_v50/verification.json')['groups']
    assert summary['last_verified_groups']==groups
    assert summary['last_verified_account_progress']==[dict(account=a['account'],known_calendar_rows=a['known_calendar_rows'],first_interruption=a['first_interruption']) for a in prior['accounts']]
    for name,digest in summary['input_sha256'].items():assert sha(ROOT/name)==digest,name
    for name in ['qualified_win_rate','whole_history_net_metrics','probabilities','weighted_result','global_return_bounds']:
        assert summary[name] is None
    for name in ['model_retrained','parameter_search','actual_broker_reconciled','strict_pit_qualified','old_outputs_modified']:
        assert summary[name] is False
    assert summary['primary_dates_added']==summary['new_settlement_events']==0
    assert summary['new_http_requests']==19 and summary['new_pdf_responses']==8
    source=saved('reports_v3/asr_v51/source_verification.json')
    assert source['status']=='PASS_SOURCE_PROVENANCE_CONFLICT_PRESERVED'
    assert (source['unique_documents'],source['unique_pages'],source['exact_citations'])==(8,60,94)
    assert source['cross_document_date_conflict_preserved'] and source['annual_zeros_remain_plan_scoped']
    assert not source['date_overlays'] and not source['settlement_candidates']
    assert source['rejected_html_responses']==5 and source['unavailable_budget_selections']==4
    preserved=saved('reports_v3/asr_v51/preservation_verification.json')
    assert preserved['status']=='PASS' and preserved['checked_file_count']==1220
    assert preserved['old_outputs_unchanged']==83 and preserved['historical_weights_unchanged']==56 and preserved['bundle_unchanged']
    for name,digest in preserved['checked_sha256'].items():assert sha(ROOT/name)==digest,name
    tests=saved('reports_v3/asr_v51/test_results.json')
    assert tests['status']=='PASS' and tests['tests']==162
    assert tests['output_sha256']==sha(PUB/'test_log.txt') and not tests['new_market_replayed']
    next_step=saved('research/asr_v52_next_step_protocol.json')
    assert {t['announcement_id'] for t in next_step['source_targets']}=={'63778960','63778961'}
    assert not any(next_step[k] for k in ['source_collected','source_reviewed','new_replay_run','model_retrained'])
    for name,digest in next_step['input_sha256'].items():assert sha(ROOT/name)==digest,name
    baseline='75903d5'
    for name in ['MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        before=subprocess.check_output(['git','show',baseline+':'+name],cwd=ROOT).decode()
        assert (ROOT/name).read_text().endswith(before.split('\n\n',1)[1]),name
    before=subprocess.check_output(['git','show',baseline+':README.md'],cwd=ROOT).decode()
    assert (ROOT/'README.md').read_text().endswith(before[before.index('## 历史v10'):])
    previous=json.loads(subprocess.check_output(['git','show',baseline+':reports_v3/validation.json'],cwd=ROOT))
    now=saved('reports_v3/validation.json')
    assert all(now[k]==v for k,v in previous.items() if k!='latest_research')
    assert now['prior_latest_research_before_v51']==previous['latest_research']
    assert now['latest_research']=='asr_v51_primary_source_conflict_audit' and now[now['latest_research']]==summary
    links=0
    for name in [REPORT,'README.md','MODEL_STATUS.md','CHANGELOG.md','reports_v3/fix_log.md']:
        raw=(ROOT/name).read_text()
        current=raw if name==REPORT else raw[:raw.index('## 历史v10')] if name=='README.md' else raw.split('## ')[1]
        assert 'v51' in current and 'PAPER_ONLY_BLOCKED' in current
        for target in re.findall(r'\]\(([^)]+)\)',current):
            if '://' not in target and not target.startswith('#'):
                assert ((ROOT/name).parent/target.split('#')[0]).exists(),(name,target)
                links+=1
    for revision in ['75e059c','64b308f','3b9f179','7a4e0d2','75903d5']:
        subprocess.run(['git','merge-base','--is-ancestor',revision,commit],cwd=ROOT,check=True)
    result=dict(status='PASS',publication_commit=commit,frozen_file_sha256={n:sha(ROOT/n) for n in contract['publication_files']},
        new_market_replay=False,source_unique_pages=60,source_exact_citations=94,tests=162,
        prior_accounts_preserved=18,prior_account_groups=groups,local_links_checked=links,
        next_source_collected=False,qualified_win_rate=None,whole_history_net_metrics=None)
    with (PUB/'release_verification.json').open('x') as f:json.dump(result,f,ensure_ascii=False,indent=2);f.write('\n')
    print('PASS v51 publication: source-only decision,conflicting years,all prior accounts and v52 exact leads agree')


if __name__=='__main__':run(sys.argv[1])
