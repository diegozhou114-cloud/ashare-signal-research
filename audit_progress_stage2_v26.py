"""Rebuild all 216 cumulative source-review rows from v25, stage1 and stage2."""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import json

from audit_term_review_v26 import ROOT, load, sha, RATIOS, CLOCKS

PUB = ROOT/'reports_v3/asr_v26/stage2'


def audit_stage2_progress():
    population = load('reports_v3/asr_v25/event_candidates.json')
    v25 = {e['index']: e for e in load('reports_v3/asr_v25/conflict_review.json')['events']}
    stage1 = {e['index']: e for e in load('reports_v3/asr_v26/stage1_source_review.json')['events']}
    stage2 = {e['index']: e for e in load('reports_v3/asr_v26/stage2/source_review.json')['events']}
    rows = load('reports_v3/asr_v26/stage2/term_review_progress.json')
    summary = load('reports_v3/asr_v26/stage2/summary.json')
    assert len(population) == len(rows) == len({r['index'] for r in rows}) == 216
    assert set(v25).isdisjoint(stage1) and set(v25).isdisjoint(stage2) and set(stage1).isdisjoint(stage2)
    expected_ratios = 0
    for source, row in zip(population, rows):
        assert all(source[k] == row[k] for k in ['index', 'symbol', 'ex_date'])
        index = source['index']; modern = stage2.get(index, stage1.get(index)); old = v25.get(index)
        state = ('ISSUER_TERMS_COMPLETE' if modern and modern['issuer_terms_complete'] else
                 'PARTIAL_SOURCE_FIELDS' if modern or old else 'UNREVIEWED')
        assert row['review_state'] == state
        for key in RATIOS:
            value = modern['fields'][key]['value'] if modern else old['field_level_ratios'].get(key) if old else None
            assert row['source_verified_ratios'][key] == value
            expected_ratios += value is not None
        assert all(row[k] is False for k in ['settlement_pass', 'account_allocation_verified', 'books_posted'])
        if index in stage2:
            assert row['source_review'] == 'reports_v3/asr_v26/stage2/source_review.json'
    counts = dict(Counter(r['review_state'] for r in rows))
    assert counts == summary['cumulative_review_states'] == {'PARTIAL_SOURCE_FIELDS': 37, 'UNREVIEWED': 178, 'ISSUER_TERMS_COMPLETE': 1}
    assert expected_ratios == summary['cumulative_source_verified_ratio_fields'] == 62
    assert len(v25)+len(stage1)+len(stage2) == summary['cumulative_reviewed_events'] == 38
    assert summary['issuer_terms_complete'] == 1 and summary['full_event_terms_remaining'] == 215
    cases = load('reports_v3/asr_v25/cases.json')
    assert len(cases) == summary['targets'] == 770
    assert sum(c['model'] == 'asr' for c in cases) == summary['asr_targets'] == 630
    selected = [c for c in cases if c['event_index'] in stage2]
    assert len(selected) == summary['stage2_associations'] == 72
    assert dict(Counter(c['model'] for c in selected)) == summary['stage2_associations_by_model'] == {'asr': 60, 'ridge': 9, 'tsp_reversal_adapted': 3}
    assert summary['stage2_ratio_fields_verified'] == sum(e['fields'][k]['value'] is not None for e in stage2.values() for k in RATIOS) == 29
    assert summary['stage2_clock_fields_verified'] == sum(e['fields'][k]['value'] is not None for e in stage2.values() for k in CLOCKS) == 26
    assert summary['stage2_issuer_complete_events'] == sum(e['issuer_terms_complete'] for e in stage2.values()) == 0
    for p, digest in summary['output_sha256'].items():
        assert sha(ROOT/p) == digest
    assert sha(ROOT/summary['coverage_file']) == summary['coverage_sha256'] == '90022fda12be6d59e058b717af1215ae1b58386b296b0c290dad99c69dd32c86'
    assert sha(ROOT/'models_v3/bundle.joblib') == summary['model_bundle_sha256'] == 'a4da94dfb2471fee6c15a5373a7dc9edac56a9d67b4482b0b2c1567d868a9d37'
    tests = load('reports_v3/asr_v26/stage2/test_results.json')
    assert tests['passed'] and tests['model_unchanged'] and tests['tests_run'] == summary['regression_tests'] == 506
    assert tests['modules'] == load('reports_v3/asr_v26/test_results.json')['modules']+['test_term_stage2_v26']
    assert summary['qualified_win_rate'] is None and summary['new_settlement_passes'] == 0
    for key in ['new_pnl_computed', 'model_retrained', 'new_market_backtest', 'strict_pit_complete', 'win_rate_improvement_proven', 'settlement_arithmetic_verification_performed']:
        assert summary[key] is False
    assert summary['settlement_arithmetic_error_cny'] is None and summary['network_requests'] == summary['original_overdue_batches_closed'] == 0
    assert summary['status'] == 'PAPER_ONLY_BLOCKED' and summary['capital_cny'] == 200000 and summary['short_term_cap_fraction'] == 1.0
    return dict(status='PASS_ALL216_CUMULATIVE_PROGRESS_NOT_SETTLEMENT', audited_at=datetime.now(timezone.utc).isoformat(),
                reviewed_events=38, issuer_complete_events=1, partial_events=37, unreviewed_events=178, ratio_fields_verified=62,
                stage2_associations=72, coverage_unchanged=True, model_unchanged=True, new_settlement_passes=0, qualified_win_rate=None,
                source_sha256={Path(__file__).name: sha(Path(__file__))},
                output_sha256={str(p.relative_to(ROOT)): sha(p) for p in [PUB/'summary.json', PUB/'term_review_progress.json']})


if __name__ == '__main__':
    target = PUB/'progress_audit.json'
    assert not target.exists(), 'Do not overwrite progress audit'
    result = audit_stage2_progress()
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n'); print(result)
