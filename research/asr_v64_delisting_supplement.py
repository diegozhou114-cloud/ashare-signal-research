"""Append announced delisting context; never close a position or rewrite v64 status."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v64_delisting_supplement.json'
REVIEW = 'research/asr_v64_delisting_review.json'
SOURCE = 'research/asr_v64_delisting_supplement.py'


def read(path):
    return json.loads((ROOT/path).read_text())


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    assert commit and (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    return commit


def rows(path):
    with (ROOT/path).open() as handle:
        return list(csv.DictReader(handle))


def run():
    commits = {p: sealed(p) for p in [SPEC, REVIEW, SOURCE]}
    spec, review = read(SPEC), read(REVIEW)
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    assert review['registration_sha256'] == sha(SPEC)
    assert read('reports_v3/asr_v64/batch12/verification.json')['status'] == 'PASS'
    dates = rows('reports_v3/asr_v64/batch12/exact_date_inventory.csv')
    legs = rows('reports_v3/asr_v64/batch12/execution_constraints.csv')
    assert len(dates) == 327 and len(legs) == 860
    targets = {(r['symbol'], r['exact_date']) for r in spec['target_dates']}
    assert len(targets) == 3 and targets <= {(r['symbol'], r['exact_date']) for r in dates}
    events = {e['symbol']: e for e in review['events']}
    assert len(events) == len(review['events']) == 2
    assert set(events) == {d['symbol'] for d in spec['sources']}
    for event in events.values():
        assert event['source_proves_announced_schedule'] is True
        assert event['actual_exchange_removal_independently_verified'] is False
        assert event['original_signal_pit_available'] is event['actual_exit_or_recovery_verified'] is False
    calendar = [r['date'] for r in rows('data_research/time_extension_v4/bars/sh000300.csv')]
    assert calendar == sorted(set(calendar))
    for event in events.values():
        if event['announced_last_exchange_session']:
            assert event['delisting_date_basis'] == 'LAST_SESSION_PLUS_REGISTERED_BENCHMARK_NEXT_SESSION'
            index = calendar.index(event['announced_last_exchange_session'])
            assert event['announced_delisting_date'] == calendar[index+1]

    def annotate(symbol, day):
        result = dict(delisting_supplement_state='OUTSIDE_REGISTERED_DELISTING_SUPPLEMENT',
                      delisting_event_id='', announced_last_exchange_session='', announced_delisting_date='',
                      announced_delisting_date_basis='', delisting_actual_exchange_removal_verified=False,
                      delisting_actual_exit_or_recovery_verified=False, delisting_original_signal_pit_certified=False,
                      delisting_exact_target_status_promoted=False, delisting_supplement_new_fill=False)
        if (symbol, day) in targets:
            event = events[symbol]
            last = event['announced_last_exchange_session']
            state = ('AFTER_ANNOUNCED_FINAL_EXCHANGE_SESSION' if last and day > last else
                     'LATER_DELISTING_CONTEXT_WITHOUT_EXACT_TARGET_STATUS_PROOF')
            result.update(delisting_supplement_state=state, delisting_event_id=event['event_id'],
                          announced_last_exchange_session=last or '',
                          announced_delisting_date=event['announced_delisting_date'],
                          announced_delisting_date_basis=event['delisting_date_basis'])
        return result

    inventory = [dict(r, **annotate(r['symbol'], r['exact_date'])) for r in dates]
    constraints = []
    for row in legs:
        extra = annotate(row['symbol'], row['exact_benchmark_date'])
        state = extra['delisting_supplement_state']
        action = 'BASE_CONSTRAINT_RETAINED_NOT_REVIEWED_HERE'
        if state == 'AFTER_ANNOUNCED_FINAL_EXCHANGE_SESSION':
            assert row['leg'] in ['entry', 'exit']
            action = ('DO_NOT_SIMULATE_NEW_MAIN_EXCHANGE_ENTRY_AFTER_ANNOUNCED_FINAL_SESSION' if row['leg'] == 'entry'
                      else 'POST_FINAL_SESSION_EXIT_AND_RESIDUAL_EQUITY_UNVERIFIED')
        elif state == 'LATER_DELISTING_CONTEXT_WITHOUT_EXACT_TARGET_STATUS_PROOF':
            action = 'EXACT_DATE_STATUS_UNRESOLVED_DESPITE_LATER_DELISTING_NOTICE'
        constraints.append(dict(row, **extra, separate_execution_review_constraint=action))
    out = ROOT/spec['output']
    out.mkdir(parents=True, exist_ok=False)
    for name, records in [('exact_date_annotations.csv', inventory), ('execution_annotations.csv', constraints)]:
        with (out/name).open('x', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(records[0]), lineterminator='\n')
            writer.writeheader(); writer.writerows(records)
    summary = dict(status='DELISTING_SCHEDULE_CONTEXT_ONLY_EXECUTION_AND_SETTLEMENT_BLOCKED',
                   sealed_input_commits=commits, input_sha256=spec['input_sha256'],
                   original_dates_preserved=len(inventory), original_legs_preserved=len(constraints),
                   registered_target_dates=len(targets), reviewed_cached_documents=len(spec['sources']),
                   reviewed_pages=len(review['visual_reviews']), exact_span_proofs=len(review['proofs']),
                   annotated_date_states=dict(Counter(r['delisting_supplement_state'] for r in inventory)),
                   separate_execution_review_constraints=dict(Counter(r['separate_execution_review_constraint'] for r in constraints)),
                   frozen_v64_state_columns_unchanged=True, original_signal_pit_certified=False,
                   exact_target_status_promotions=0, actual_exchange_removals_independently_verified=0,
                   actual_exits_or_recoveries_verified=0, source_timing_at_signal_verified=False,
                   historical_last_price_or_zero_value_used=False, new_http_requests=0, new_quotes=0,
                   new_fills=0, new_account_replays=0, model_changed=False,
                   qualified_win_rate=None, whole_history_net_metrics=None,
                   output_sha256={name: sha(str((out/name).relative_to(ROOT))) for name in
                                  ['exact_date_annotations.csv', 'execution_annotations.csv']})
    with (out/'summary.json').open('x') as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps({k:v for k,v in summary.items() if k != 'input_sha256'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    run()
