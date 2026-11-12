"""Prove executor parity, apply frozen primary dates, replay all12 accounts."""
import ast
from datetime import datetime, timezone
from io import StringIO
import json
import subprocess
import time

import pandas as pd

from asr_inputs_v35 import registered_inputs, write_new
from asr_reference_ingest import ROOT, sha
from asr_replay_v8 import calendar, verified_manifest
from asr_validation_v11 import NAMES
from physical_replay_v36 import PhysicalReplay
from run_asr_physical_v35 import FrozenFrames, json_value

OLD = ROOT/'data_research/asr_v35'
OUT = ROOT/'data_research/asr_v36'
PUB = ROOT/'reports_v3/asr_v36'


def normalized_csv(frame):
    result = pd.read_csv(StringIO(frame.to_csv(index=False)), dtype=str).fillna('')
    for k in ('physical_shares', 'tax_shares'):
        if k in result:
            result[k] = result[k].map(lambda x: json.dumps(ast.literal_eval(x), sort_keys=True) if x else x)
    if 'overdue_batches' in result:
        # Missing suffix rows make pandas export an otherwise integral field as float.
        result['overdue_batches'] = result.overdue_batches.map(lambda x: str(int(float(x))) if x else x)
    return result


def compare_csv(actual, path, date_before=None, date_field='date'):
    expected = pd.read_csv(path, dtype=str).fillna('')
    if date_before:
        actual = actual[actual[date_field].lt(pd.Timestamp(date_before))] if pd.api.types.is_datetime64_any_dtype(actual[date_field]) else actual[actual[date_field].lt(date_before)]
        expected = expected[expected[date_field].lt(date_before)]
    actual, expected = normalized_csv(actual), normalized_csv(expected)
    pd.testing.assert_frame_equal(actual.reset_index(drop=True), expected[actual.columns].reset_index(drop=True), check_exact=True)


def checked_review():
    plan_path = 'research/asr_v36_replay_plan.json'
    assert (ROOT/plan_path).read_bytes() == subprocess.check_output(['git', 'show', '913be46:'+plan_path], cwd=ROOT)
    plan = json.loads((ROOT/plan_path).read_text())
    assert sha(ROOT/plan['base_executor']) == plan['base_sha256']
    assert sha(PUB/'source_review.json') == plan['source_review_sha256']
    assert (PUB/'source_review.json').read_bytes() == subprocess.check_output(['git', 'show', '085e9a5:reports_v3/asr_v36/source_review.json'], cwd=ROOT)
    review = json.loads((PUB/'source_review.json').read_text())
    for d in review['documents']:
        assert sha(ROOT/d['source_file']) == d['source_sha256']
    return review


def overlay_dates(catalog, review):
    result = catalog.copy()
    result['record_date_primary_verified'] = False
    result['primary_date_source_v36'] = None
    result['record_date_before_v36'] = result.record_date
    for e in review['events']:
        mask = result.symbol.eq(e['symbol']) & result.ex_date.eq(e['ex_date'])
        assert mask.sum() == 1
        r, x = e['fields']['record_date']['value'], e['fields']['ex_date']['value']
        assert e['primary_dates_verified'] and pd.Timestamp(e['announcement_date']) <= pd.Timestamp(r) < pd.Timestamp(x)
        assert x == e['ex_date']
        result.loc[mask, 'record_date'] = r
        result.loc[mask, 'record_date_primary_verified'] = True
        result.loc[mask, 'primary_date_source_v36'] = e['implementation_source_id']
    return result


def run():
    if (PUB/'summary.json').exists():
        raise FileExistsError('Successful v36 run exists; never overwrite')
    started = time.monotonic()
    registered_inputs()
    verified_manifest()
    review = checked_review()
    old_summary = json.loads((ROOT/'reports_v3/asr_v35/summary.json').read_text())
    for p, h in old_summary['output_sha256'].items():
        assert sha(ROOT/p) == h
    inputs = json.loads((ROOT/'reports_v3/asr_v35/input_readiness.json').read_text())
    for p, h in inputs['output_sha256'].items():
        assert sha(ROOT/p) == h
    sessions = calendar()
    scores = pd.read_parquet(OLD/'scores.parquet')
    events = json.loads((OLD/'cash_events.json').read_text())
    factors = pd.read_csv(ROOT/'reports_v3/asr_v35/factor_observations.csv').to_dict('records')
    catalog = pd.read_csv(ROOT/'reports_v3/asr_v35/event_readiness.csv')
    frames = FrozenFrames()
    parity = []
    for old in old_summary['accounts']:
        t = time.monotonic()
        replay = PhysicalReplay(sessions, scores, old['strategy'], old['slippage_bps'], frames, catalog, events, factors)
        summary, equity, orders, batches, candidates = replay.run()
        assert summary == {k:v for k,v in old.items() if k != 'account'}, old['account']
        for kind, f in [('equity', equity), ('orders', orders), ('batches', batches), ('candidates', candidates)]:
            compare_csv(f, OLD/f'{old["account"]}__{kind}.csv')
        parity.append(dict(account=old['account'], status='PASS', full_calendar_rows=len(equity),
            candidates=len(candidates), elapsed_seconds=time.monotonic()-t))
        print('FULL_OLD_PARITY', old['account'], 'PASS', flush=True)
    parity_path = PUB/'old_executor_parity.json'
    if parity_path.exists():
        previous = json.loads(parity_path.read_text())
        assert previous['status'] == 'PASS'
        assert [r['account'] for r in previous['accounts']] == [r['account'] for r in parity]
    else:
        write_new(parity_path, dict(status='PASS', accounts=parity,
            generic_flag_does_not_change_old_inputs=True, suffix_lookup_is_value_preserving=True))
    updated = overlay_dates(catalog, review)
    updated.to_csv(PUB/'event_readiness.csv', index=False)
    summaries, outputs, exclusions = [], {}, []
    for old in old_summary['accounts']:
        account = old['account']
        replay = PhysicalReplay(sessions, scores, old['strategy'], old['slippage_bps'], frames, updated, events, factors)
        summary, equity, orders, batches, candidates = replay.run()
        summary['account'] = account
        first = old['first_interruption']['date']
        compare_csv(equity, OLD/f'{account}__equity.csv', first)
        compare_csv(orders, OLD/f'{account}__orders.csv', first)
        # Full candidate choices remain equal; only execution outcome may change.
        prior = pd.read_csv(OLD/f'{account}__candidates.csv', dtype=str).fillna('')
        for name in ['signal_date', 'symbol', 'rank', 'score']:
            left = normalized_csv(candidates[[name]])
            right = normalized_csv(prior[[name]])
            pd.testing.assert_frame_equal(left, right, check_exact=True)
        for kind, f in [('equity', equity), ('orders', orders), ('batches', batches), ('candidates', candidates)]:
            p = OUT/f'{account}__{kind}.csv'
            if p.exists():
                raise FileExistsError(p)
            f.to_csv(p, index=False)
            outputs[str(p.relative_to(ROOT))] = sha(p)
        p = OUT/f'{account}__ledger.json'
        write_new(p, json_value(dict(journal=replay.ledger.receipts, claims=replay.ledger.claims,
            physical_lots=replay.ledger.physical_lots, tax_lots=replay.ledger.tax_lots,
            tax_disposals=replay.ledger.tax_disposals, last_cash=replay.ledger.cash,
            last_ledger_session=replay.ledger.day, last_session_closed=replay.ledger.closed)))
        outputs[str(p.relative_to(ROOT))] = sha(p)
        for e in review['events']:
            date = e['fields']['record_date']['value']
            row = equity[equity.date.eq(date)]
            known = len(row) == 1 and row.iloc[0].state == 'KNOWN_DIAGNOSTIC'
            quantity = row.iloc[0].physical_shares.get(e['symbol'], 0) if known else None
            exclusions.append(dict(account=account, symbol=e['symbol'], ex_date=e['ex_date'], record_date=date,
                record_close_known=known, physical_qty=quantity,
                claim_state='NO_ENTITLEMENT_ZERO_RECORD_HOLDING' if quantity == 0 else 'ACCOUNT_ALREADY_UNRESOLVED' if quantity is None else 'ENTITLEMENT_REQUIRES_ADAPTER'))
        summaries.append(summary)
        print(json.dumps(summary, ensure_ascii=False), flush=True)
    pd.DataFrame(summaries).to_csv(PUB/'accounts.csv', index=False)
    pd.DataFrame(exclusions).to_csv(PUB/'reviewed_event_exposures.csv', index=False)
    outputs.update({str(p.relative_to(ROOT)): sha(p) for p in [PUB/'event_readiness.csv', PUB/'accounts.csv', PUB/'reviewed_event_exposures.csv', PUB/'old_executor_parity.json']})
    result = dict(name='asr', phase='v36-primary-dates-and-common-physical-replay',
        generated_at=datetime.now(timezone.utc).isoformat(), status='PAPER_ONLY_BLOCKED',
        registration_commit='77ccbb5', pagination_commit='76b2f68', source_review_commit='085e9a5', replay_plan_commit='913be46',
        source_review_sha256=sha(PUB/'source_review.json'), primary_record_dates_added=3,
        new_cash_adapter_events=0, pure_cash_adapter_events=len(events),
        strategies=list(NAMES), costs_bps=[5,10,20], capital_cny=200000, short_term_cap_fraction=1,
        sessions=len(sessions), signal_sessions=len(sessions[::5]), quality_retained_instruments=3413,
        canonical_candidate_events=len(updated), old_observed_events=662, old_associations=2038,
        full_old_12_account_parity=True, old_known_prefix_preserved=True, full_candidate_choices_preserved=True,
        accounts=summaries, historical_results_already_observed=True, new_final_holdout=False,
        model_retrained=False, parameter_search=False, whole_history_net_metrics=None, qualified_win_rate=None,
        all_action_types_supported=False, strict_pit_qualified=False, live_trading_approved=False,
        implementation_sha256={name: sha(ROOT/name) for name in ['physical_replay_v36.py','run_asr_physical_v36.py','record_primary_v36.py','collect_primary_v36.py']},
        output_sha256=outputs, network_requests=14, elapsed_seconds=time.monotonic()-started)
    write_new(PUB/'summary.json', result)


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        write_new(PUB/f'replay_failure_{time.time_ns()}.json', dict(error=repr(exc)))
        raise
