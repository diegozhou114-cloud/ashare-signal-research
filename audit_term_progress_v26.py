"""Rebuild the whole216 field-review population independently of the static progress report."""
from collections import Counter
from datetime import datetime,timezone
import json
from pathlib import Path
from audit_term_review_v26 import ROOT,PUB,load,sha


def audit():
    events=load('reports_v3/asr_v25/event_candidates.json')
    prior=load('reports_v3/asr_v25/conflict_review.json')['events']
    reviewed=load('reports_v3/asr_v26/stage1_source_review.json')['events']
    actual=load('reports_v3/asr_v26/term_review_progress.json')
    summary=load('reports_v3/asr_v26/summary.json')
    assert len(events)==len(actual)==216 and len({e['index'] for e in actual})==216
    fields=['gross_cash_per_share','bonus_per_share','transfer_per_share']
    assert {e['index'] for e in prior}.isdisjoint({e['index'] for e in reviewed})
    for source,row in zip(events,actual):
        assert all(row[k]==source[k] for k in ['index','symbol','ex_date'])
        new=next((e for e in reviewed if e['index']==source['index']),None)
        old=next((e for e in prior if e['index']==source['index']),None)
        expected='ISSUER_TERMS_COMPLETE' if new and new['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS' if new or old else 'UNREVIEWED'
        assert row['review_state']==expected
        for key in fields:
            value=new['fields'][key]['value'] if new else old['field_level_ratios'].get(key) if old else None
            assert row['source_verified_ratios'][key]==value
        assert all(row[k] is False for k in ['settlement_pass','account_allocation_verified','books_posted'])
    assert dict(Counter(e['review_state'] for e in actual))==summary['cumulative_review_states']
    assert sum(v is not None for e in actual for v in e['source_verified_ratios'].values())==summary['cumulative_source_verified_ratio_fields']==33
    assert len(prior)+len(reviewed)==summary['cumulative_reviewed_events']==18
    assert sum(e['issuer_terms_complete'] for e in reviewed)==summary['issuer_terms_complete']==1
    assert summary['full_event_terms_remaining']==216-summary['issuer_terms_complete']==215
    cases=load('reports_v3/asr_v25/cases.json');indices={e['index'] for e in reviewed}
    selected=[c for c in cases if c['event_index'] in indices]
    complete=[c for c in cases if any(e['index']==c['event_index'] and e['issuer_terms_complete'] for e in reviewed)]
    assert len(selected)==summary['stage1_associations']==47
    assert dict(Counter(c['model'] for c in selected))==summary['stage1_associations_by_model']
    assert len(complete)==summary['issuer_complete_associations']==3
    assert dict(Counter(c['model'] for c in complete))==summary['issuer_complete_associations_by_model']
    assert summary['stage1_ratio_fields_verified']==sum(e['fields'][k]['value'] is not None for e in reviewed for k in fields)==14
    clocks=['cash_pay_date_announced','share_credit_date_announced','first_trading_date_announced']
    assert summary['stage1_clock_fields_verified']==sum(e['fields'][k]['value'] is not None for e in reviewed for k in clocks)==14
    assert summary['stage1_clock_fields_not_applicable_explicit_zero_shares']==sum(e['fields'][k]['status']=='NOT_APPLICABLE_EXPLICIT_ZERO_SHARES' for e in reviewed for k in clocks)==2
    assert summary['coverage_sha256']==sha(ROOT/summary['coverage_file'])=='90022fda12be6d59e058b717af1215ae1b58386b296b0c290dad99c69dd32c86'
    for p,h in summary['output_sha256'].items():assert sha(ROOT/p)==h
    tests=load('reports_v3/asr_v26/test_results.json');assert tests['passed'] and tests['tests_run']==summary['regression_tests']==476 and tests['model_unchanged']
    assert summary['qualified_win_rate'] is None and summary['new_settlement_passes']==0 and summary['new_pnl_computed'] is False
    return dict(status='PASS_ALL216_PROGRESS_NOT_SETTLEMENT',audited_at=datetime.now(timezone.utc).isoformat(),events=216,
        reviewed_events=18,issuer_complete_events=1,partial_events=17,unreviewed_events=198,ratio_fields_verified=33,
        stage1_associations=47,coverage_unchanged=True,new_settlement_passes=0,qualified_win_rate=None,
        source_sha256={Path(__file__).name:sha(Path(__file__))},
        output_sha256={p:sha(ROOT/p) for p in ['reports_v3/asr_v26/summary.json','reports_v3/asr_v26/term_review_progress.json']})


if __name__=='__main__':
    value=audit();target=PUB/'progress_audit.json'
    if target.exists():raise ValueError('Do not overwrite completed audit receipt')
    target.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n');print(value)
