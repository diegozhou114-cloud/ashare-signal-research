"""Publish a new cumulative view without rewriting any earlier review or coverage."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json

from prepare_term_stage2_v26 import ROOT, PUB, checked_spec, sha


def publish_stage2_progress():
    spec = checked_spec()
    previous = json.loads((ROOT/spec['prior_progress']).read_text())
    review = json.loads((PUB/'source_review.json').read_text())['events']
    tests = json.loads((PUB/'test_results.json').read_text())
    audit = json.loads((PUB/'evidence_audit.json').read_text())
    assert tests['passed'] and tests['model_unchanged'] and audit['independent_code_path']
    rows = deepcopy(previous)
    for e in review:
        r = next(r for r in rows if r['index'] == e['index'])
        assert r['review_state'] == 'UNREVIEWED'
        r.update(review_state='ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS',
                 source_verified_ratios={k: e['fields'][k]['value'] for k in r['source_verified_ratios']},
                 source_review='reports_v3/asr_v26/stage2/source_review.json')
    target = PUB/'term_review_progress.json'
    assert not target.exists(), 'Do not overwrite progress'
    target.write_text(json.dumps(rows, ensure_ascii=False, indent=2)+'\n')
    cases = json.loads((ROOT/'reports_v3/asr_v25/cases.json').read_text())
    selected = [c for c in cases if c['event_index'] in spec['stage2_event_indices']]
    states = dict(Counter(r['review_state'] for r in rows))
    summary = dict(name='asr', phase='v26-source-terms-stage2', status='PAPER_ONLY_BLOCKED',
                   generated_at=datetime.now(timezone.utc).isoformat(), preregistration_commit='9c6e4ec', review_contract_commit='9110a91',
                   total_scope_events=216, targets=770, asr_targets=630, capital_cny=200000, short_term_cap_fraction=1.0,
                   stage2_event_count=len(review), stage2_documents=21, stage2_pages_visually_reviewed=73, stage2_reading_sheets=22,
                   stage2_associations=len(selected), stage2_associations_by_model=dict(Counter(c['model'] for c in selected)),
                   stage2_ratio_fields_verified=audit['ratios_verified'], stage2_clock_fields_verified=audit['clocks_verified'],
                   stage2_issuer_complete_events=0,
                   cumulative_reviewed_events=sum(r['review_state'] != 'UNREVIEWED' for r in rows),
                   cumulative_source_verified_ratio_fields=sum(v is not None for r in rows for v in r['source_verified_ratios'].values()),
                   cumulative_review_states=states, issuer_terms_complete=states.get('ISSUER_TERMS_COMPLETE', 0),
                   full_event_terms_remaining=216-states.get('ISSUER_TERMS_COMPLETE', 0),
                   coverage_file=spec['coverage_file'], coverage_sha256=sha(ROOT/spec['coverage_file']), coverage_unchanged=True,
                   model_bundle_sha256=sha(ROOT/'models_v3/bundle.joblib'), model_retrained=False, new_market_backtest=False,
                   new_settlement_passes=0, new_pnl_computed=False, qualified_win_rate=None, win_rate_improvement_proven=False,
                   strict_pit_complete=False, original_overdue_batches_closed=0,
                   settlement_arithmetic_verification_performed=False, settlement_arithmetic_error_cny=None,
                   network_requests=0, regression_tests=tests['tests_run'], external_review='NOT_USED_USER_REQUEST',
                   output_sha256={str(p.relative_to(ROOT)): sha(p) for p in [target, PUB/'source_review.json', PUB/'evidence_audit.json', PUB/'test_results.json']})
    target = PUB/'summary.json'
    assert not target.exists(), 'Do not overwrite summary'
    target.write_text(json.dumps(summary, ensure_ascii=False, indent=2)+'\n'); print(summary)


if __name__ == '__main__':
    publish_stage2_progress()
