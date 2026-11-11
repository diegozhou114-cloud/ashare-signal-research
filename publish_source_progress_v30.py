"""Merge a sequential fixed batch without changing earlier progress or coverage."""
import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import json

from prepare_source_terms_v30 import ROOT, REGISTRATION, checked_spec, batch_scope, sha, write_new


def publish(batch_id):
    spec = checked_spec(); batch, pub, _ = batch_scope(spec, batch_id)
    ordinal = next(i for i, b in enumerate(spec['batches']) if b['batch_id'] == batch_id)
    prior = spec['prior_progress'] if ordinal == 0 else 'reports_v3/asr_v30/'+spec['batches'][ordinal-1]['batch_id']+'/term_review_progress.json'
    if ordinal:
        receipt = json.loads((ROOT/prior).with_name('evidence_audit.json').read_text())
        assert receipt['independent_code_path'] and receipt['full216_progress_verified']
    rows = deepcopy(json.loads((ROOT/prior).read_text()))
    review = json.loads((pub/'source_review.json').read_text()); tests = json.loads((pub/'test_results.json').read_text())
    assert tests['passed'] and tests['model_unchanged'] and tests['network_requests'] == 0
    assert [e['index'] for e in review['events']] == batch['event_indices']
    assert len(rows) == 216 and len({r['index'] for r in rows}) == 216
    for e in review['events']:
        r = next(r for r in rows if r['index'] == e['index'])
        assert r['review_state'] == 'UNREVIEWED'
        r.update(review_state='ISSUER_TERMS_COMPLETE' if e['issuer_terms_complete'] else 'PARTIAL_SOURCE_FIELDS',
                 source_verified_ratios={k: e['fields'][k]['value'] for k in r['source_verified_ratios']},
                 source_review=str((pub/'source_review.json').relative_to(ROOT)))
    progress = pub/'term_review_progress.json'; write_new(progress, rows)
    cases = json.loads((ROOT/'reports_v3/asr_v25/cases.json').read_text()); assert len(cases) == 770
    selected = [c for c in cases if c['event_index'] in batch['event_indices']]
    complete = [c for c in cases if any(c['event_index'] == e['index'] and e['issuer_terms_complete'] for e in review['events'])]
    states = dict(Counter(r['review_state'] for r in rows)); pack = json.loads((pub/'visual_pack.json').read_text())
    summary = dict(name='asr', phase='v30-'+batch_id, registration_commit=REGISTRATION,
        generated_at=datetime.now(timezone.utc).isoformat(), status='PAPER_ONLY_BLOCKED', prior_progress=prior,
        batch_events=len(pack), batch_documents=sum(len(e['documents']) for e in pack),
        batch_pages_visually_reviewed=sum(len(d['pages']) for e in pack for d in e['documents']),
        batch_reading_sheets=len(json.loads((pub/'reading_sheets.json').read_text())),
        batch_associations=len(selected), batch_associations_by_model=dict(Counter(c['model'] for c in selected)),
        batch_ratio_fields_verified=sum(e['fields'][k]['value'] is not None for e in review['events'] for k in rows[0]['source_verified_ratios']),
        batch_clock_fields_verified=sum(e['fields'][k]['value'] is not None for e in review['events'] for k in ['cash_pay_date_announced', 'share_credit_date_announced', 'first_trading_date_announced']),
        batch_issuer_complete_events=sum(e['issuer_terms_complete'] for e in review['events']),
        batch_issuer_complete_associations=len(complete), batch_issuer_complete_associations_by_model=dict(Counter(c['model'] for c in complete)),
        total_scope_events=216, total_scope_associations=770, total_scope_asr_associations=630,
        full_coverage_observed_events=662, full_coverage_associations=2038,
        cumulative_review_states=states, cumulative_reviewed_events=sum(r['review_state'] != 'UNREVIEWED' for r in rows),
        cumulative_source_verified_ratio_fields=sum(v is not None for r in rows for v in r['source_verified_ratios'].values()),
        full_event_terms_remaining=216-states.get('ISSUER_TERMS_COMPLETE', 0),
        registered178_reviewed=sum(r['review_state'] != 'UNREVIEWED' for r in rows if r['index'] in spec['remaining_event_indices']),
        registered178_remaining=sum(r['review_state'] == 'UNREVIEWED' for r in rows if r['index'] in spec['remaining_event_indices']),
        full178_review_complete=all(r['review_state'] != 'UNREVIEWED' for r in rows if r['index'] in spec['remaining_event_indices']),
        full216_review_complete=all(r['review_state'] != 'UNREVIEWED' for r in rows),
        independent_audit_required=True, independent_audit_status_at_freeze='PENDING_INDEPENDENT_AUDIT',
        coverage_file=spec['coverage_file'], coverage_sha256=sha(ROOT/spec['coverage_file']), coverage_unchanged=True,
        model_bundle_sha256=sha(ROOT/'models_v3/bundle.joblib'), model_retrained=False, new_market_backtest=False,
        capital_cny=200000, short_term_cap_fraction=1.0, original_overdue_batches_closed=0,
        new_settlement_passes=0, new_pnl_computed=False, qualified_win_rate=None, win_rate_improvement_proven=False,
        real_settlement_error_cny=None, network_requests=0, regression_tests=tests['tests_run'],
        output_sha256={str(p.relative_to(ROOT)): sha(p) for p in [progress, pub/'source_review.json', pub/'test_results.json', pub/'visual_pack.json', pub/'reading_sheets.json']})
    write_new(pub/'summary.json', summary); print(summary)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(); parser.add_argument('batch_id'); publish(parser.parse_args().batch_id)
