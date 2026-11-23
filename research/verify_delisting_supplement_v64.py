"""Independently bind delisting quotes, five images and append-only annotations."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
SPEC = 'research/asr_v64_delisting_supplement.json'
REVIEW = 'research/asr_v64_delisting_review.json'


def sha(path):
    return hashlib.sha256((ROOT/path).read_bytes()).hexdigest()


def read(path):
    return json.loads((ROOT/path).read_text())


def rows(path):
    with (ROOT/path).open() as handle:
        return list(csv.DictReader(handle))


def sealed(path):
    commit = subprocess.check_output(['git', 'log', '-1', '--format=%H', '--', path], cwd=ROOT, text=True).strip()
    assert commit and (ROOT/path).read_bytes() == subprocess.check_output(['git', 'show', commit+':'+path], cwd=ROOT)
    return commit


def verify():
    spec, review = read(SPEC), read(REVIEW)
    registrations = [sealed(p) for p in [SPEC, REVIEW, 'research/asr_v64_delisting_supplement.py',
                                        'research/verify_delisting_supplement_v64.py']]
    assert sha(SPEC) == review['registration_sha256']
    for path, digest in spec['input_sha256'].items():
        assert sha(path) == digest, path
    sources = {d['announcement_id']: d for d in spec['sources']}
    texts = {}
    for ident, source in sources.items():
        assert sha(source['source_file']) == source['source_sha256']
        origin = read(source['registration_origin'])
        if ident == '1205169251':
            assert all(origin[k] == source[k] for k in
                       ['symbol', 'announcement_id', 'published_date', 'url', 'source_file', 'source_sha256'])
        else:
            entry = next(r for r in origin if r.get('name') == 'sh600321_1220416714')
            assert source['source_file'] == 'data_research/asr_v10/http/'+entry['file']
            assert source['url'] == entry['url'] and source['source_sha256'] == entry['sha256']
        texts.update({(ident, i): p.extract_text() or '' for i, p in enumerate(PdfReader(ROOT/source['source_file']).pages, 1)})
    visuals = {(v['announcement_id'], v['page']): v for v in review['visual_reviews']}
    assert len(visuals) == len(review['visual_reviews']) == len(texts) == 5
    assert set(visuals) == set(texts)
    proofs = {p['proof_id']: p for p in review['proofs']}
    assert len(proofs) == len(review['proofs']) == 8
    for proof in proofs.values():
        key = proof['announcement_id'], proof['page']
        assert texts[key][proof['start']:proof['end']] == proof['quote']
        assert proof['source_sha256'] == sources[key[0]]['source_sha256']
        assert proof['visually_reviewed'] is True
    compact = lambda p: ''.join(proofs[p]['quote'].split())
    assert '000511' in compact('511_issuer') and '600321' in compact('321_issuer')
    assert '本公告日（2018年7月17日）为公司股票在退市整理期交易的最后一个交易日' in compact('511_final_session')
    assert '退市整理期届满的次一个交易日，深圳证券交易所对公司股票予以摘牌' in compact('511_next_session_removal')
    assert '终止上市暨摘牌日为2024年6月27日' in compact('321_announced_delisting')
    assert '不适用退市整理期' in compact('321_no_terminal_trading_period')
    assert '将进入' in compact('321_transfer_plan_only') and '另行公告' in compact('321_transfer_plan_only')
    assert '将向中国结算上海分公司申请' in compact('321_registration_still_to_apply')
    assert all('停牌' not in text for (ident, n), text in texts.items() if ident == '1220416714')
    for visual in visuals.values():
        source = sources[visual['announcement_id']]
        assert visual['source_file'] == source['source_file']
        assert visual['source_sha256'] == source['source_sha256']
        assert sha(visual['image']) == visual['image_sha256'] and visual['actually_visually_reviewed'] is True
    with tempfile.TemporaryDirectory(prefix='asr-v64-delisting-audit-') as temp:
        for i, (key, visual) in enumerate(sorted(visuals.items())):
            prefix = str(Path(temp)/str(i))
            subprocess.run(['pdftoppm', '-f', str(key[1]), '-l', str(key[1]), '-singlefile', '-scale-to', '1500',
                            '-png', str(ROOT/visual['source_file']), prefix], check=True, capture_output=True)
            assert hashlib.sha256(Path(prefix+'.png').read_bytes()).hexdigest() == visual['image_sha256']
    calendar = [r['date'] for r in rows('data_research/time_extension_v4/bars/sh000300.csv')]
    assert calendar == sorted(set(calendar))
    assert calendar[calendar.index('2018-07-17')+1] == '2018-07-18'
    events = {e['symbol']: e for e in review['events']}
    assert len(events) == len(review['events']) == 2
    for event in events.values():
        assert event['announcement_id'] in sources
        assert sources[event['announcement_id']]['symbol'] == event['symbol']
        assert all(proofs[p]['announcement_id'] == event['announcement_id'] for p in event['proof_ids'])
        assert event['actual_exchange_removal_independently_verified'] is False
        assert event['original_signal_pit_available'] is event['actual_exit_or_recovery_verified'] is False
    assert events['sz000511']['announced_last_exchange_session'] == '2018-07-17'
    assert events['sz000511']['announced_delisting_date'] == '2018-07-18'
    assert events['sz000511']['delisting_date_basis'] == 'LAST_SESSION_PLUS_REGISTERED_BENCHMARK_NEXT_SESSION'
    assert events['sh600321']['announced_last_exchange_session'] is None
    assert events['sh600321']['announced_delisting_date'] == '2024-06-27'
    assert events['sh600321']['delisting_date_basis'] == 'EXPLICIT_DATED_ISSUER_NOTICE'
    out = spec['output']
    names = ['summary.json', 'exact_date_annotations.csv', 'execution_annotations.csv']
    commits = [sealed(out+'/'+name) for name in names]
    assert len(set(commits)) == 1
    for commit in registrations:
        assert commit != commits[0]
        assert subprocess.run(['git', 'merge-base', '--is-ancestor', commit, commits[0]], cwd=ROOT).returncode == 0
    targets = {(r['symbol'], r['exact_date']) for r in spec['target_dates']}
    assert targets == {('sz000511', '2018-07-18'), ('sz000511', '2018-07-25'), ('sh600321', '2024-06-04')}
    dates = rows(out+'/exact_date_annotations.csv'); legs = rows(out+'/execution_annotations.csv')
    old_dates = rows('reports_v3/asr_v64/batch12/exact_date_inventory.csv')
    old_legs = rows('reports_v3/asr_v64/batch12/execution_constraints.csv')
    assert len(dates) == len(old_dates) == 327 and len(legs) == len(old_legs) == 860
    date_columns = {'delisting_supplement_state', 'delisting_event_id', 'announced_last_exchange_session',
                    'announced_delisting_date', 'announced_delisting_date_basis', 'delisting_actual_exchange_removal_verified',
                    'delisting_actual_exit_or_recovery_verified', 'delisting_original_signal_pit_certified',
                    'delisting_exact_target_status_promoted', 'delisting_supplement_new_fill'}
    for old_records, records, day_column, is_leg in [(old_dates, dates, 'exact_date', False),
                                                   (old_legs, legs, 'exact_benchmark_date', True)]:
        for before, after in zip(old_records, records):
            assert all(after[k] == v for k, v in before.items())
            assert set(after) == set(before) | date_columns | ({'separate_execution_review_constraint'} if is_leg else set())
            key = before['symbol'], before[day_column]
            adopted = key in targets
            expected_state = ('AFTER_ANNOUNCED_FINAL_EXCHANGE_SESSION' if adopted and key[0] == 'sz000511' else
                              'LATER_DELISTING_CONTEXT_WITHOUT_EXACT_TARGET_STATUS_PROOF' if adopted else
                              'OUTSIDE_REGISTERED_DELISTING_SUPPLEMENT')
            assert after['delisting_supplement_state'] == expected_state
            event = events[key[0]] if adopted else None
            for column, field in [('delisting_event_id', 'event_id'), ('announced_last_exchange_session', 'announced_last_exchange_session'),
                                  ('announced_delisting_date', 'announced_delisting_date'), ('announced_delisting_date_basis', 'delisting_date_basis')]:
                assert after[column] == ((event[field] or '') if event else '')
            for field in date_columns - {'delisting_supplement_state', 'delisting_event_id', 'announced_last_exchange_session',
                                         'announced_delisting_date', 'announced_delisting_date_basis'}:
                assert after[field] == 'False'
            if is_leg:
                expected = 'BASE_CONSTRAINT_RETAINED_NOT_REVIEWED_HERE'
                if adopted and key[0] == 'sz000511':
                    expected = ('DO_NOT_SIMULATE_NEW_MAIN_EXCHANGE_ENTRY_AFTER_ANNOUNCED_FINAL_SESSION' if before['leg'] == 'entry'
                                else 'POST_FINAL_SESSION_EXIT_AND_RESIDUAL_EQUITY_UNVERIFIED')
                elif adopted:
                    expected = 'EXACT_DATE_STATUS_UNRESOLVED_DESPITE_LATER_DELISTING_NOTICE'
                assert after['separate_execution_review_constraint'] == expected
    summary = read(out+'/summary.json')
    expected_summary = dict(status='DELISTING_SCHEDULE_CONTEXT_ONLY_EXECUTION_AND_SETTLEMENT_BLOCKED',
                            original_dates_preserved=327, original_legs_preserved=860,
                            registered_target_dates=3, reviewed_cached_documents=2, reviewed_pages=5,
                            exact_span_proofs=8, frozen_v64_state_columns_unchanged=True,
                            original_signal_pit_certified=False, historical_last_price_or_zero_value_used=False)
    assert all(summary[k] == v for k, v in expected_summary.items())
    assert summary['input_sha256'] == spec['input_sha256']
    assert summary['sealed_input_commits'] == {p: sealed(p) for p in
               [SPEC, REVIEW, 'research/asr_v64_delisting_supplement.py']}
    assert summary['annotated_date_states'] == dict(Counter(r['delisting_supplement_state'] for r in dates))
    assert summary['separate_execution_review_constraints'] == dict(Counter(r['separate_execution_review_constraint'] for r in legs))
    assert summary['registered_target_dates'] == 3 and summary['reviewed_pages'] == 5 and summary['exact_span_proofs'] == 8
    for field in ['exact_target_status_promotions', 'actual_exchange_removals_independently_verified',
                  'actual_exits_or_recoveries_verified', 'new_http_requests', 'new_quotes', 'new_fills', 'new_account_replays']:
        assert summary[field] == 0
    assert summary['qualified_win_rate'] is summary['whole_history_net_metrics'] is None
    assert summary['model_changed'] is summary['source_timing_at_signal_verified'] is False
    for name, digest in summary['output_sha256'].items():
        assert sha(out+'/'+name) == digest
    assert all(line.startswith('A\t') for line in subprocess.check_output(
        ['git', 'diff', '--name-status', spec['preserve_base_commit']], cwd=ROOT, text=True).splitlines())
    assert sha('research/macos_sim_probe.swift') == 'e8e18b8080fee29c765e746fed4707d086ecb5498e781940ee12025e1ebcba6b'
    result = dict(status='PASS_DELISTING_SCHEDULE_SUPPLEMENT_ONLY_EXECUTION_AND_SETTLEMENT_UNVERIFIED',
                  result_commit=commits[0], original_dates_preserved=327, original_legs_preserved=860,
                  primary_documents_reextracted=2, independently_checked_quotes=8,
                  independently_rerendered_pages=5, after_announced_final_session_dates=2,
                  later_notice_without_target_date_proof=1, exact_target_status_promotions=0,
                  frozen_v64_status_and_constraints_preserved=True, all_prior_tracked_files_preserved=True,
                  no_cash_or_position_recovery_invented=True, new_http_requests=0, new_fills=0,
                  new_account_replays=0, qualified_win_rate=None, whole_history_net_metrics=None,
                  evidence_sha256={p: sha(p) for p in [SPEC, REVIEW, 'research/asr_v64_delisting_supplement.py',
                      'research/verify_delisting_supplement_v64.py']+[out+'/'+name for name in names]})
    with (ROOT/out/'verification.json').open('x') as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2); handle.write('\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    verify()
