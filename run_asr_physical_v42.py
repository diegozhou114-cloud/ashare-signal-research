"""Frozen old-input parity followed by all12 new-source diagnostic accounts."""
from datetime import datetime, timezone
import json
import subprocess
import time

import pandas as pd

from asr_inputs_v35 import registered_inputs, write_new
from asr_reference_ingest import ROOT, sha
from asr_replay_v8 import calendar, verified_manifest
from physical_replay_v37 import PhysicalReplay
from run_asr_physical_v35 import FrozenFrames, json_value
from run_asr_physical_v36 import compare_csv, normalized_csv

OLD = ROOT/'data_research/asr_v41'
OUT = ROOT/'data_research/asr_v42'
PUB = ROOT/'reports_v3/asr_v42'


def checked_sources():
    name = 'research/asr_v42_replay_plan.json'
    assert (ROOT/name).read_bytes() == subprocess.check_output(['git', 'show', '84784fe:'+name], cwd=ROOT)
    plan = json.loads((ROOT/name).read_text())
    for p, h in plan['input_sha256'].items():
        assert sha(ROOT/p) == h, p
    return json.loads((PUB/'source_review.json').read_text())


def overlay_dates(catalog, review):
    result = catalog.copy()
    result['primary_date_source_v42'] = None
    result['record_date_before_v42'] = result.record_date
    for e in review['events']:
        mask = result.symbol.eq(e['symbol']) & result.ex_date.eq(e['ex_date'])
        assert mask.sum() == 1
        r = e['fields']['record_date']['value']
        assert e['primary_dates_verified'] and pd.Timestamp(e['announcement_date']) <= pd.Timestamp(r) < pd.Timestamp(e['ex_date'])
        result.loc[mask, 'record_date'] = r
        result.loc[mask, 'record_date_primary_verified'] = True
        result.loc[mask, 'primary_date_source_v42'] = e['implementation_source_id']
    return result


def run():
    if (PUB/'summary.json').exists():
        raise FileExistsError('Successful v42 run exists; never overwrite')
    started = time.monotonic()
    registered_inputs(); verified_manifest()
    review = checked_sources()
    old_summary = json.loads((ROOT/'reports_v3/asr_v41/summary.json').read_text())
    for p, h in old_summary['output_sha256'].items():
        assert sha(ROOT/p) == h
    sessions = calendar()
    scores = pd.read_parquet(ROOT/'data_research/asr_v35/scores.parquet')
    cash = json.loads((ROOT/'data_research/asr_v35/cash_events.json').read_text())
    factors = pd.read_csv(ROOT/'reports_v3/asr_v35/factor_observations.csv').to_dict('records')
    catalog = pd.read_csv(ROOT/'reports_v3/asr_v41/event_readiness.csv')
    inherited = json.loads((ROOT/'data_research/asr_v41/added_events.json').read_text())
    cash += [e for e in inherited if not e.get('literal_mixed_coefficients')]
    mixed = [e for e in inherited if e.get('literal_mixed_coefficients')]
    frames, parity = FrozenFrames(), []
    for old in old_summary['accounts']:
        replay = PhysicalReplay(sessions, scores, old['strategy'], old['slippage_bps'], frames, catalog, cash, factors, mixed_events=mixed)
        summary, equity, orders, batches, candidates = replay.run()
        assert summary == {k:v for k,v in old.items() if k != 'account'}, old['account']
        for kind, f in [('equity',equity),('orders',orders),('batches',batches),('candidates',candidates)]:
            compare_csv(f, OLD/f'{old["account"]}__{kind}.csv')
        parity.append(dict(account=old['account'], status='PASS', full_calendar_rows=len(equity), candidates=len(candidates)))
        print('OLD_INPUT_PARITY', old['account'], 'PASS', flush=True)
    write_new(PUB/'old_executor_parity.json', dict(status='PASS', accounts=parity))
    updated = overlay_dates(catalog, review)
    added = []
    cash += [e for e in added if not e.get('literal_mixed_coefficients')]
    mixed += [e for e in added if e.get('literal_mixed_coefficients')]
    updated.to_csv(PUB/'event_readiness.csv', index=False)
    write_new(OUT/'added_events.json', inherited+added)
    summaries, outputs, exposures = [], {}, []
    for old in old_summary['accounts']:
        account = old['account']
        replay = PhysicalReplay(sessions, scores, old['strategy'], old['slippage_bps'], frames, updated, cash, factors, mixed_events=mixed)
        summary, equity, orders, batches, candidates = replay.run()
        summary['account'] = account
        first = old['first_interruption']['date']
        compare_csv(equity, OLD/f'{account}__equity.csv', first)
        compare_csv(orders, OLD/f'{account}__orders.csv', first)
        prior = pd.read_csv(OLD/f'{account}__candidates.csv', dtype=str).fillna('')
        for name in ['signal_date','symbol','rank','score']:
            pd.testing.assert_frame_equal(normalized_csv(candidates[[name]]), normalized_csv(prior[[name]]), check_exact=True)
        for kind, f in [('equity',equity),('orders',orders),('batches',batches),('candidates',candidates)]:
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
            quantity = row.iloc[0].physical_shares.get(e['symbol'],0) if known else None
            claims = [c for c in replay.ledger.claims if c['event']['symbol'] == e['symbol'] and c['event']['ex_date'] == e['ex_date']]
            exposures.append(dict(account=account, symbol=e['symbol'], ex_date=e['ex_date'], record_date=date,
                record_close_known=known, physical_qty=quantity, claims=len(claims), paid_claims=sum(c['paid'] for c in claims),
                tax_paid_cny=str(sum((c['tax_paid'] for c in claims), 0)),
                claim_state='NO_ENTITLEMENT_ZERO_RECORD_HOLDING' if quantity == 0 else 'ACCOUNT_UNRESOLVED' if quantity is None else 'SUPPORTED_DIAGNOSTIC_CLAIM' if claims else 'UNKNOWN'))
        summaries.append(summary)
        print('ACCOUNT', account, json.dumps(summary), flush=True)
    pd.DataFrame(summaries).to_csv(PUB/'accounts.csv', index=False)
    pd.DataFrame(exposures).to_csv(PUB/'reviewed_event_exposures.csv', index=False)
    for p in [PUB/'event_readiness.csv',PUB/'accounts.csv',PUB/'reviewed_event_exposures.csv',PUB/'old_executor_parity.json',OUT/'added_events.json']:
        outputs[str(p.relative_to(ROOT))] = sha(p)
    requests = json.loads((PUB/'requests.json').read_text())
    write_new(PUB/'summary.json', dict(name='asr', phase='v42-primary-source-only-common-replay',
        generated_at=datetime.now(timezone.utc).isoformat(), status='PAPER_ONLY_BLOCKED', registration_commit='d3b539a',
        source_review_commit='84784fe', replay_plan_commit='84784fe',
        source_review_sha256=sha(PUB/'source_review.json'), unchanged_executor=True,
        primary_record_dates_added=28, pure_cash_adapter_events=len(cash), mixed_adapter_events=len(mixed),
        capital_cny=200000, short_term_cap_fraction=1, sessions=len(sessions), quality_retained_instruments=3413,
        canonical_candidate_events=len(updated), old_observed_events=662, old_associations=2038,
        full_old_12_account_parity=True, old_known_prefix_preserved=True, full_candidate_choices_preserved=True,
        accounts=summaries, historical_results_already_observed=True, new_final_holdout=False, model_retrained=False,
        parameter_search=False, whole_history_net_metrics=None, qualified_win_rate=None, actual_broker_reconciled=False,
        mixed_tax_age_certified=False, all_action_types_supported=False, strict_pit_qualified=False, live_trading_approved=False,
        implementation_sha256={p:sha(ROOT/p) for p in ['physical_replay_v37.py','mixed_settlement_v37.py','run_asr_physical_v42.py','record_primary_v42.py','collect_primary_v42.py']},
        output_sha256=outputs, network_requests=len(requests), failed_network_requests=sum(r['state']=='ERROR' for r in requests),
        elapsed_seconds=time.monotonic()-started))


if __name__ == '__main__':
    try:
        run()
    except Exception as exc:
        write_new(PUB/f'replay_failure_{time.time_ns()}.json', dict(error=repr(exc)))
        raise
